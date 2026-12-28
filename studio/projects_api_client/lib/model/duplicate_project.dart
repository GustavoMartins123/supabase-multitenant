//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class DuplicateProject {
  /// Returns a new [DuplicateProject] instance.
  DuplicateProject({
    this.copyData = false,
    required this.newName,
    required this.originalPublicRef,
  });

  bool copyData;

  String newName;

  String originalPublicRef;

  @override
  bool operator ==(Object other) => identical(this, other) || other is DuplicateProject &&
    other.copyData == copyData &&
    other.newName == newName &&
    other.originalPublicRef == originalPublicRef;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (copyData.hashCode) +
    (newName.hashCode) +
    (originalPublicRef.hashCode);

  @override
  String toString() => 'DuplicateProject[copyData=$copyData, newName=$newName, originalPublicRef=$originalPublicRef]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
      json[r'copy_data'] = this.copyData;
      json[r'new_name'] = this.newName;
      json[r'original_public_ref'] = this.originalPublicRef;
    return json;
  }

  /// Returns a new [DuplicateProject] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static DuplicateProject? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return DuplicateProject(
        copyData: mapValueOfType<bool>(json, r'copy_data') ?? false,
        newName: mapValueOfType<String>(json, r'new_name')!,
        originalPublicRef: mapValueOfType<String>(json, r'original_public_ref')!,
      );
    }
    return null;
  }

  static List<DuplicateProject> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <DuplicateProject>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = DuplicateProject.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, DuplicateProject> mapFromJson(dynamic json) {
    final map = <String, DuplicateProject>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = DuplicateProject.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of DuplicateProject-objects as value to a dart map
  static Map<String, List<DuplicateProject>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<DuplicateProject>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = DuplicateProject.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
    'new_name',
    'original_public_ref',
  };
}


