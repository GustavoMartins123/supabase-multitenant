import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:seletor_de_projetos/widgets/project_settings/env_setting_field.dart';
import 'package:seletor_de_projetos/widgets/project_settings/env_settings_metadata.dart';

SettingMeta _metaFor(String key) {
  return kEnvSettings.firstWhere((item) => item.key == key);
}

class _ControlledEnvField extends StatefulWidget {
  const _ControlledEnvField({
    super.key,
    required this.meta,
    required this.initialValue,
    this.onChanged,
  });

  final SettingMeta meta;
  final String initialValue;
  final ValueChanged<String>? onChanged;

  @override
  State<_ControlledEnvField> createState() => _ControlledEnvFieldState();
}

class _ControlledEnvFieldState extends State<_ControlledEnvField> {
  late String _value;

  @override
  void initState() {
    super.initState();
    _value = widget.initialValue;
  }

  void setExternalValue(String value) {
    setState(() => _value = value);
  }

  @override
  Widget build(BuildContext context) {
    return EnvSettingField(
      meta: widget.meta,
      value: _value,
      enabled: true,
      onChanged: (next) {
        widget.onChanged?.call(next);
        setState(() => _value = next);
      },
    );
  }
}

Widget _host(Widget child) {
  return MaterialApp(
    home: Scaffold(
      body: Center(child: child),
    ),
  );
}

void main() {
  test('implicit flow setting is absent from metadata sets', () {
    const removedKey = 'GOTRUE_EXTERNAL_IMPLICIT_FLOW_ENABLED';
    final keys = kEnvSettings.map((item) => item.key).toList();
    expect(keys.toSet().length, keys.length);
    expect(keys, isNot(contains(removedKey)));
    expect(kEnvBooleanKeys, isNot(contains(removedKey)));
  });

  testWidgets(
    'network allowlist field preserves dots, colons, brackets, hyphens, uppercase and spaces',
    (tester) async {
      final meta = _metaFor('FUNCTIONS_ALLOWED_NETWORK_HOSTS');
      final changes = <String>[];
      const typed = 'api.openai.com:443, [2001:db8::1]:8443';

      await tester.pumpWidget(
        _host(
          _ControlledEnvField(
            meta: meta,
            initialValue: '',
            onChanged: changes.add,
          ),
        ),
      );

      final fieldFinder = find.byType(TextField);
      await tester.enterText(fieldFinder, typed);
      await tester.pump();

      final field = tester.widget<TextField>(fieldFinder);
      expect(field.controller!.text, typed);
      expect(changes, [typed]);

      const withUpperAndHyphen = 'API-v2.OpenAI.COM:443, [2001:db8::1]:8443';
      await tester.enterText(fieldFinder, withUpperAndHyphen);
      await tester.pump();
      expect(tester.widget<TextField>(fieldFinder).controller!.text,
          withUpperAndHyphen);

      await tester.enterText(fieldFinder, 'api.openai.com:443*%\n\\');
      await tester.pump();
      expect(tester.widget<TextField>(fieldFinder).controller!.text,
          'api.openai.com:443');
    },
  );

  testWidgets('schemas field preserves uppercase, underscores, commas and spaces',
      (tester) async {
    final meta = _metaFor('PGRST_DB_SCHEMAS');
    await tester.pumpWidget(
      _host(_ControlledEnvField(meta: meta, initialValue: '')),
    );

    final fieldFinder = find.byType(TextField);
    await tester.enterText(fieldFinder, 'public, App_v1');
    await tester.pump();
    expect(
      tester.widget<TextField>(fieldFinder).controller!.text,
      'public, App_v1',
    );
  });

  testWidgets('fallback text field denies only newline, carriage return and nul',
      (tester) async {
    const customMeta = SettingMeta(
      key: 'CUSTOM_TEXT_SETTING',
      label: 'Custom',
      description: 'Custom text',
      type: EnvFieldType.text,
      category: 'Test',
    );

    await tester.pumpWidget(
      _host(_ControlledEnvField(meta: customMeta, initialValue: '')),
    );

    final fieldFinder = find.byType(TextField);
    await tester.enterText(fieldFinder, 'A-z/1:2\r\n\u0000ok');
    await tester.pump();
    expect(
      tester.widget<TextField>(fieldFinder).controller!.text,
      'A-z/1:2ok',
    );
  });

  testWidgets(
    'mid-string edits preserve cursor position and controller instance for text and number fields',
    (tester) async {
      for (final meta in [
        _metaFor('FUNCTIONS_ALLOWED_NETWORK_HOSTS'),
        _metaFor('JWT_EXPIRY'),
      ]) {
        final isText = meta.type == EnvFieldType.text;
        final initial = isText ? 'api.com:443' : '123456';
        final expected = isText ? 'apix.com:443' : '1239456';
        const cursorIndex = 3;

        final key = GlobalKey<_ControlledEnvFieldState>();
        await tester.pumpWidget(
          _host(
            _ControlledEnvField(
              key: key,
              meta: meta,
              initialValue: initial,
            ),
          ),
        );

        final fieldFinder = find.byType(TextField);
        await tester.tap(fieldFinder);
        await tester.pump();

        final controller = tester.widget<TextField>(fieldFinder).controller!;
        controller.selection = const TextSelection.collapsed(offset: cursorIndex);
        await tester.pump();

        tester.testTextInput.updateEditingValue(
          TextEditingValue(
            text: expected,
            selection: const TextSelection.collapsed(offset: cursorIndex + 1),
          ),
        );
        await tester.pump();

        final updatedField = tester.widget<TextField>(fieldFinder);
        expect(identical(updatedField.controller, controller), isTrue);
        expect(controller.text, expected);
        expect(
          controller.selection,
          const TextSelection.collapsed(offset: cursorIndex + 1),
        );

        key.currentState!.setExternalValue(expected);
        await tester.pump();
        expect(
          controller.selection,
          const TextSelection.collapsed(offset: cursorIndex + 1),
        );

        final shorter = isText ? 'a.co:8' : '42';
        final expectedClampedOffset = (cursorIndex + 1).clamp(0, shorter.length);
        key.currentState!.setExternalValue(shorter);
        await tester.pump();
        expect(controller.text, shorter);
        expect(
          controller.selection,
          TextSelection.collapsed(offset: expectedClampedOffset),
        );
      }
    },
  );

  testWidgets(
    'switching field key updates text and collapses selection to end',
    (tester) async {
      final firstMeta = _metaFor('FUNCTIONS_ALLOWED_NETWORK_HOSTS');
      final secondMeta = _metaFor('PGRST_DB_SCHEMAS');

      await tester.pumpWidget(
        _host(
          EnvSettingField(
            meta: firstMeta,
            value: 'api.openai.com:443',
            enabled: true,
            onChanged: (_) {},
          ),
        ),
      );

      final fieldFinder = find.byType(TextField);
      await tester.tap(fieldFinder);
      await tester.pump();
      final controller = tester.widget<TextField>(fieldFinder).controller!;
      controller.selection = const TextSelection.collapsed(offset: 2);

      await tester.pumpWidget(
        _host(
          EnvSettingField(
            meta: secondMeta,
            value: 'public,storage',
            enabled: true,
            onChanged: (_) {},
          ),
        ),
      );
      await tester.pump();

      expect(controller.text, 'public,storage');
      expect(
        controller.selection,
        const TextSelection.collapsed(offset: 'public,storage'.length),
      );
    },
  );

  testWidgets('disposing the widget disposes its TextEditingController',
      (tester) async {
    for (final meta in [
      _metaFor('FUNCTIONS_ALLOWED_NETWORK_HOSTS'),
      _metaFor('JWT_EXPIRY'),
    ]) {
      await tester.pumpWidget(
        _host(
          EnvSettingField(
            meta: meta,
            value: meta.type == EnvFieldType.text ? 'api.openai.com:443' : '3600',
            enabled: true,
            onChanged: (_) {},
          ),
        ),
      );

      final controller = tester.widget<TextField>(find.byType(TextField)).controller!;
      await tester.pumpWidget(_host(const SizedBox.shrink()));
      await tester.pump();

      expect(
        () => controller.addListener(() {}),
        throwsA(isA<FlutterError>()),
      );
      expect(tester.takeException(), isNull);
    }
  });
}
