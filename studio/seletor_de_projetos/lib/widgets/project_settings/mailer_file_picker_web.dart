import 'dart:async';
import 'dart:convert';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

Future<String?> pickMailerHtml() async {
  final picker = web.HTMLInputElement()
    ..type = 'file'
    ..accept = '.html,.htm,text/html';
  final selection = Completer<web.File?>();
  late final JSFunction onChange;
  late final JSFunction onCancel;
  onChange = ((web.Event _) {
    if (!selection.isCompleted) {
      final files = picker.files;
      selection.complete(
        files != null && files.length > 0 ? files.item(0) : null,
      );
    }
  }).toJS;
  onCancel = ((web.Event _) {
    if (!selection.isCompleted) selection.complete(null);
  }).toJS;
  picker.addEventListener('change', onChange);
  picker.addEventListener('cancel', onCancel);
  picker.click();
  try {
    final file = await selection.future;
    if (file == null) return null;
    if (file.size == 0 || file.size > 1024 * 1024) {
      throw const FormatException('O HTML deve conter entre 1 byte e 1 MB.');
    }
    final buffer = (await file.arrayBuffer().toDart).toDart;
    return utf8.decode(Uint8List.view(buffer), allowMalformed: false);
  } finally {
    picker.removeEventListener('change', onChange);
    picker.removeEventListener('cancel', onCancel);
    picker.remove();
  }
}
