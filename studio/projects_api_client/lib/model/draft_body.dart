//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class DraftBody {
  /// Returns a new [DraftBody] instance.
  DraftBody({
    required this.expectedRevision,
    this.files = const [],
  });

  String? expectedRevision;

  List<CodeFile> files;

  @override
  bool operator ==(Object other) => identical(this, other) || other is DraftBody &&
    other.expectedRevision == expectedRevision &&
    _deepEquality.equals(other.files, files);

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (expectedRevision == null ? 0 : expectedRevision!.hashCode) +
    (files.hashCode);

  @override
  String toString() => 'DraftBody[expectedRevision=$expectedRevision, files=$files]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
    if (this.expectedRevision != null) {
      json[r'expected_revision'] = this.expectedRevision;
    } else {
      json[r'expected_revision'] = null;
    }
      json[r'files'] = this.files;
    return json;
  }

  /// Returns a new [DraftBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static DraftBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{r'expected_revision'};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return DraftBody(
        expectedRevision: mapValueOfType<String>(json, r'expected_revision'),
        files: CodeFile.listFromJson(json[r'files']),
      );
    }
    return null;
  }

  static List<DraftBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <DraftBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = DraftBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, DraftBody> mapFromJson(dynamic json) {
    final map = <String, DraftBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = DraftBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of DraftBody-objects as value to a dart map
  static Map<String, List<DraftBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<DraftBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = DraftBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
    'expected_revision',
    'files',
  };
}

