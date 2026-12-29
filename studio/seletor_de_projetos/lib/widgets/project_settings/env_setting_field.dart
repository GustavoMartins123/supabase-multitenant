import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../supabase_colors.dart';
import 'env_settings_metadata.dart';

class EnvSettingField extends StatefulWidget {
  const EnvSettingField({
    super.key,
    required this.meta,
    required this.value,
    required this.onChanged,
    required this.enabled,
    this.error,
  });

  final SettingMeta meta;
  final String? value;
  final ValueChanged<String> onChanged;
  final bool enabled;
  final String? error;

  @override
  State<EnvSettingField> createState() => _EnvSettingFieldState();
}

class _EnvSettingFieldState extends State<EnvSettingField> {
  late final TextEditingController _controller;

  @override
  void initState() {
    super.initState();
    _controller = TextEditingController(text: widget.value ?? '');
  }

  @override
  void didUpdateWidget(covariant EnvSettingField oldWidget) {
    super.didUpdateWidget(oldWidget);
    final nextText = widget.value ?? '';
    if (_controller.text != nextText) {
      final oldSelection = _controller.selection;
      final sameField = oldWidget.meta.key == widget.meta.key &&
          oldWidget.meta.type == widget.meta.type;
      final nextSelection = sameField && oldSelection.isValid
          ? TextSelection(
              baseOffset: oldSelection.baseOffset.clamp(0, nextText.length),
              extentOffset: oldSelection.extentOffset.clamp(0, nextText.length),
              affinity: oldSelection.affinity,
              isDirectional: oldSelection.isDirectional,
            )
          : TextSelection.collapsed(offset: nextText.length);
      _controller.value = TextEditingValue(
        text: nextText,
        selection: nextSelection,
      );
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  bool _isTrue(String? value) {
    if (value == null) return false;
    final v = value.trim().toLowerCase();
    return v == 'true' || v == '1' || v == 'yes';
  }

  String _formatBytes(int bytes) {
    if (bytes < 1024) return '$bytes B';

    const units = ['KB', 'MB', 'GB', 'TB', 'PB'];
    double size = bytes.toDouble();
    int unitIndex = -1;

    while (size >= 1024 && unitIndex < units.length - 1) {
      size /= 1024;
      unitIndex++;
    }

    if (unitIndex == 1 && size >= 1000) {
      size /= 1024;
      unitIndex++;
    }

    return '${size.toStringAsFixed(2)} ${units[unitIndex]}';
  }

  List<TextInputFormatter> _textInputFormattersForKey(String key) {
    switch (key) {
      case 'FUNCTIONS_ALLOWED_NETWORK_HOSTS':
        return [
          FilteringTextInputFormatter.allow(RegExp(r'[a-zA-Z0-9._:\-\[\], ]')),
        ];
      case 'PGRST_DB_SCHEMAS':
        return [
          FilteringTextInputFormatter.allow(RegExp(r'[a-zA-Z0-9_, ]')),
        ];
      default:
        return [
          FilteringTextInputFormatter.deny(RegExp(r'[\r\n\x00]')),
        ];
    }
  }

  InputDecoration _fieldDecoration(String? error) {
    final borderColor =
        error == null ? SupabaseColors.border : SupabaseColors.error;
    return InputDecoration(
      isDense: true,
      contentPadding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
      filled: true,
      fillColor: SupabaseColors.bg200,
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(4),
        borderSide: BorderSide(color: borderColor),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(4),
        borderSide: BorderSide(color: borderColor),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(4),
        borderSide: BorderSide(
          color: error == null ? SupabaseColors.brand : SupabaseColors.error,
          width: 1.5,
        ),
      ),
    );
  }

  Widget _buildFieldError(String error) {
    return Padding(
      padding: const EdgeInsets.only(top: 4),
      child: SizedBox(
        width: 180,
        child: Text(
          error,
          textAlign: TextAlign.right,
          style: const TextStyle(fontSize: 10, color: SupabaseColors.error),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final current = widget.value ?? '';
    final error = widget.error;
    switch (widget.meta.type) {
      case EnvFieldType.toggle:
        return SizedBox(
          height: 28,
          child: FittedBox(
            fit: BoxFit.contain,
            child: Switch(
              value: _isTrue(current),
              onChanged: widget.enabled
                  ? (v) => widget.onChanged(v ? 'true' : 'false')
                  : null,
              activeThumbColor: SupabaseColors.brand,
              inactiveThumbColor: SupabaseColors.textMuted,
              inactiveTrackColor: SupabaseColors.bg300,
            ),
          ),
        );
      case EnvFieldType.number:
        final isFileSize = widget.meta.key == 'FILE_SIZE_LIMIT';
        final bytes = int.tryParse(current) ?? 0;
        final formattedSize = _formatBytes(bytes);

        return Column(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                SizedBox(
                  width: 120,
                  height: 32,
                  child: TextField(
                    controller: _controller,
                    enabled: widget.enabled,
                    keyboardType: TextInputType.number,
                    inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                    onChanged: widget.onChanged,
                    style: const TextStyle(
                      fontSize: 12,
                      fontFamily: 'monospace',
                      color: SupabaseColors.textPrimary,
                    ),
                    decoration: _fieldDecoration(error),
                  ),
                ),
                if (isFileSize && bytes > 0) ...[
                  const SizedBox(width: 8),
                  Text(
                    '≈ $formattedSize',
                    style: const TextStyle(
                      fontSize: 11,
                      color: SupabaseColors.textMuted,
                      fontFamily: 'monospace',
                    ),
                  ),
                ],
              ],
            ),
            if (error != null) _buildFieldError(error),
          ],
        );
      case EnvFieldType.text:
        return Column(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            SizedBox(
              width: 180,
              height: 32,
              child: TextField(
                controller: _controller,
                enabled: widget.enabled,
                inputFormatters: _textInputFormattersForKey(widget.meta.key),
                onChanged: widget.onChanged,
                style: const TextStyle(
                  fontSize: 12,
                  fontFamily: 'monospace',
                  color: SupabaseColors.textPrimary,
                ),
                decoration: _fieldDecoration(error),
              ),
            ),
            if (error != null) _buildFieldError(error),
          ],
        );
    }
  }
}
