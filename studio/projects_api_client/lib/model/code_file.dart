//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class CodeFile {
  /// Returns a new [CodeFile] instance.
  CodeFile({
    required this.content,
    this.encoding,
    required this.name,
  });

  String content;

  CodeFileEncodingEnum? encoding;

  String name;

  @override
  bool operator ==(Object other) => identical(this, other) || other is CodeFile &&
    other.content == content &&
    other.encoding == encoding &&
    other.name == name;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (content.hashCode) +
    (encoding == null ? 0 : encoding!.hashCode) +
    (name.hashCode);

  @override
  String toString() => 'CodeFile[content=$content, encoding=$encoding, name=$name]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
      json[r'content'] = this.content;
    if (this.encoding != null) {
      json[r'encoding'] = this.encoding;
    } else {
      json[r'encoding'] = null;
    }
      json[r'name'] = this.name;
    return json;
  }

  /// Returns a new [CodeFile] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static CodeFile? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{r'encoding'};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return CodeFile(
        content: mapValueOfType<String>(json, r'content')!,
        encoding: CodeFileEncodingEnum.fromJson(json[r'encoding']),
        name: mapValueOfType<String>(json, r'name')!,
      );
    }
    return null;
  }

  static List<CodeFile> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <CodeFile>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = CodeFile.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, CodeFile> mapFromJson(dynamic json) {
    final map = <String, CodeFile>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = CodeFile.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of CodeFile-objects as value to a dart map
  static Map<String, List<CodeFile>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<CodeFile>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = CodeFile.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
    'content',
    'name',
  };
}


class CodeFileEncodingEnum {
  /// Instantiate a new enum with the provided [value].
  const CodeFileEncodingEnum._(this.value);

  /// The underlying value of this enum member.
  final String value;

  @override
  String toString() => value;

  String toJson() => value;

  static const utf8 = CodeFileEncodingEnum._(r'utf-8');
  static const base64 = CodeFileEncodingEnum._(r'base64');

  /// List of all possible values in this [enum][CodeFileEncodingEnum].
  static const values = <CodeFileEncodingEnum>[
    utf8,
    base64,
  ];

  static CodeFileEncodingEnum? fromJson(dynamic value) => CodeFileEncodingEnumTypeTransformer().decode(value);

  static List<CodeFileEncodingEnum> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <CodeFileEncodingEnum>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = CodeFileEncodingEnum.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }
}

/// Transformation class that can [encode] an instance of [CodeFileEncodingEnum] to String,
/// and [decode] dynamic data back to [CodeFileEncodingEnum].
class CodeFileEncodingEnumTypeTransformer {
  factory CodeFileEncodingEnumTypeTransformer() => _instance ??= const CodeFileEncodingEnumTypeTransformer._();

  const CodeFileEncodingEnumTypeTransformer._();

  String encode(CodeFileEncodingEnum data) => data.value;

  /// Decodes a [dynamic value][data] to a CodeFileEncodingEnum.
  ///
  /// If [allowNull] is true and the [dynamic value][data] cannot be decoded successfully,
  /// then null is returned. However, if [allowNull] is false and the [dynamic value][data]
  /// cannot be decoded successfully, then an [UnimplementedError] is thrown.
  ///
  /// The [allowNull] is very handy when an API changes and a new enum value is added or removed,
  /// and users are still using an old app with the old code.
  CodeFileEncodingEnum? decode(dynamic data, {bool allowNull = true}) {
    if (data != null) {
      switch (data) {
        case r'utf-8': return CodeFileEncodingEnum.utf8;
        case r'base64': return CodeFileEncodingEnum.base64;
        default:
          if (!allowNull) {
            throw ArgumentError('Unknown enum value to decode: $data');
          }
      }
    }
    return null;
  }

  /// Singleton [CodeFileEncodingEnumTypeTransformer] instance.
  static CodeFileEncodingEnumTypeTransformer? _instance;
}


