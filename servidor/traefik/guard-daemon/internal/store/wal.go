package store

import (
	"bufio"
	"bytes"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"hash/crc32"
	"io"
	"os"
	"path/filepath"
	"runtime"
)

var castagnoli = crc32.MakeTable(crc32.Castagnoli)

type walFrame struct {
	C string          `json:"c"`
	E json.RawMessage `json:"e"`
}

type walEntry struct {
	Op            string          `json:"op"`
	Seq           uint64          `json:"seq"`
	Ban           *BanRecord      `json:"ban,omitempty"`
	CIDR          string          `json:"cidr,omitempty"`
	Scope         string          `json:"scope,omitempty"`
	ResetOffenses bool            `json:"reset_offenses,omitempty"`
	Offense       *OffenseHistory `json:"offense,omitempty"`
}

type snapshotState struct {
	Epoch     string           `json:"epoch"`
	Seq       uint64           `json:"seq"`
	Bans      []BanRecord      `json:"bans"`
	Offenses  []OffenseHistory `json:"offenses"`
	Allowlist []string         `json:"allowlist"`
}

func crc32cHex(payload []byte) string {
	var buf [4]byte
	binary.BigEndian.PutUint32(buf[:], crc32.Checksum(payload, castagnoli))
	return hex.EncodeToString(buf[:])
}

func encodeFrame(payload any) ([]byte, error) {
	raw, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	var b bytes.Buffer
	b.Grow(len(raw) + 24)
	b.WriteString(`{"c":"`)
	b.WriteString(crc32cHex(raw))
	b.WriteString(`","e":`)
	b.Write(raw)
	b.WriteString("}\n")
	return b.Bytes(), nil
}

func decodeFrame(line []byte) ([]byte, error) {
	line = bytes.TrimSpace(line)
	if len(line) == 0 {
		return nil, nil
	}
	var frame walFrame
	if err := json.Unmarshal(line, &frame); err != nil {
		return nil, err
	}
	if len(frame.C) != 8 || len(frame.E) == 0 {
		return nil, errors.New("malformed frame")
	}
	want := crc32cHex(frame.E)
	if frame.C != want {
		return nil, fmt.Errorf("crc mismatch: got %s want %s", frame.C, want)
	}
	return frame.E, nil
}

func syncDir(dir string) error {
	f, err := os.Open(dir)
	if err != nil {
		return err
	}
	syncErr := f.Sync()
	closeErr := f.Close()
	if syncErr != nil {
		if runtime.GOOS == "windows" {
			return closeErr
		}
		return syncErr
	}
	return closeErr
}

type walManager struct {
	dir       string
	snapPath  string
	walPath   string
	file      *os.File
	writer    *bufio.Writer
	walBytes  int64
	snapBytes int64
	dirty     bool
}

func openWAL(dir string) (*walManager, *snapshotState, []walEntry, bool, error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, nil, nil, false, err
	}
	m := &walManager{
		dir:      dir,
		snapPath: filepath.Join(dir, "state.snap"),
		walPath:  filepath.Join(dir, "state.wal"),
	}

	var snap *snapshotState
	if raw, err := os.ReadFile(m.snapPath); err == nil {
		m.snapBytes = int64(len(raw))
		payload, decErr := decodeFrame(raw)
		if decErr != nil {
			return nil, nil, nil, false, fmt.Errorf("corrupt snapshot %s: %w", m.snapPath, decErr)
		}
		if len(payload) > 0 {
			var parsed snapshotState
			if err := json.Unmarshal(payload, &parsed); err != nil {
				return nil, nil, nil, false, fmt.Errorf("invalid snapshot payload: %w", err)
			}
			snap = &parsed
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return nil, nil, nil, false, err
	}

	var entries []walEntry
	tornTail := false
	var lastValidOffset int64
	if f, err := os.Open(m.walPath); err == nil {
		reader := bufio.NewReader(f)
		var offset int64
		for {
			line, readErr := reader.ReadBytes('\n')
			if len(line) > 0 {
				isEOF := errors.Is(readErr, io.EOF)
				payload, decErr := decodeFrame(line)
				if decErr != nil {
					if isEOF {
						tornTail = true
						break
					}
					rest, _ := reader.Peek(1)
					if len(rest) == 0 {
						_, peekErr := reader.ReadByte()
						if errors.Is(peekErr, io.EOF) {
							tornTail = true
							break
						}
					}
					_ = f.Close()
					return nil, nil, nil, false, fmt.Errorf("corrupt wal entry at offset %d: %w", offset, decErr)
				}
				if len(payload) > 0 {
					var e walEntry
					if err := json.Unmarshal(payload, &e); err != nil {
						if isEOF {
							tornTail = true
							break
						}
						_ = f.Close()
						return nil, nil, nil, false, fmt.Errorf("invalid wal json at offset %d: %w", offset, err)
					}
					entries = append(entries, e)
				}
				offset += int64(len(line))
				lastValidOffset = offset
			}
			if errors.Is(readErr, io.EOF) {
				break
			}
			if readErr != nil {
				_ = f.Close()
				return nil, nil, nil, false, readErr
			}
		}
		_ = f.Close()
	} else if !errors.Is(err, os.ErrNotExist) {
		return nil, nil, nil, false, err
	}

	wf, err := os.OpenFile(m.walPath, os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return nil, nil, nil, false, err
	}
	if tornTail {
		if err := wf.Truncate(lastValidOffset); err != nil {
			_ = wf.Close()
			return nil, nil, nil, false, err
		}
		if err := wf.Sync(); err != nil {
			_ = wf.Close()
			return nil, nil, nil, false, err
		}
	}
	endOffset, err := wf.Seek(0, io.SeekEnd)
	if err != nil {
		_ = wf.Close()
		return nil, nil, nil, false, err
	}
	m.file = wf
	m.writer = bufio.NewWriter(wf)
	m.walBytes = endOffset
	return m, snap, entries, tornTail, nil
}

func (m *walManager) append(entry walEntry) error {
	line, err := encodeFrame(entry)
	if err != nil {
		return err
	}
	if _, err := m.writer.Write(line); err != nil {
		return err
	}
	m.walBytes += int64(len(line))
	m.dirty = true
	return nil
}

func (m *walManager) flushSync() error {
	if !m.dirty {
		return nil
	}
	if err := m.writer.Flush(); err != nil {
		return err
	}
	if err := m.file.Sync(); err != nil {
		return err
	}
	m.dirty = false
	return nil
}

func (m *walManager) needsCompaction() bool {
	threshold := m.snapBytes * 2
	if threshold < (1 << 20) {
		threshold = 1 << 20
	}
	return m.walBytes > threshold
}

func (m *walManager) compact(snap snapshotState) error {
	data, err := encodeFrame(snap)
	if err != nil {
		return err
	}
	tmpPath := m.snapPath + ".tmp"
	tmp, err := os.OpenFile(tmpPath, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	if _, err := tmp.Write(data); err != nil {
		_ = tmp.Close()
		_ = os.Remove(tmpPath)
		return err
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		_ = os.Remove(tmpPath)
		return err
	}
	if err := tmp.Close(); err != nil {
		_ = os.Remove(tmpPath)
		return err
	}
	if err := os.Rename(tmpPath, m.snapPath); err != nil {
		_ = os.Remove(tmpPath)
		return err
	}
	if err := syncDir(m.dir); err != nil {
		return err
	}
	if err := m.file.Close(); err != nil {
		return err
	}
	wf, err := os.OpenFile(m.walPath, os.O_CREATE|os.O_TRUNC|os.O_RDWR, 0o600)
	if err != nil {
		return err
	}
	if err := wf.Sync(); err != nil {
		_ = wf.Close()
		return err
	}
	m.file = wf
	m.writer = bufio.NewWriter(wf)
	m.walBytes = 0
	m.snapBytes = int64(len(data))
	m.dirty = false
	return nil
}

func (m *walManager) close() error {
	var firstErr error
	if err := m.flushSync(); err != nil {
		firstErr = err
	}
	if err := m.file.Close(); err != nil && firstErr == nil {
		firstErr = err
	}
	return firstErr
}
