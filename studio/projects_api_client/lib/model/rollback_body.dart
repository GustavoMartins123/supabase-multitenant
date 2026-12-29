//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class RollbackBody {
  /// Returns a new [RollbackBody] instance.
  RollbackBody({
    required this.expectedRevision,
    required this.revision,
  });

  String? expectedRevision;

  String revision;

  @override
  bool operator ==(Object other) => identical(this, other) || other is RollbackBody &&
    other.expectedRevision == expectedRevision &&
    other.revision == revision;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (expectedRevision == null ? 0 : expectedRevision!.hashCode) +
    (revision.hashCode);

  @override
  String toString() => 'RollbackBody[expectedRevision=$expectedRevision, revision=$revision]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
    if (this.expectedRevision != null) {
      json[r'expected_revision'] = this.expectedRevision;
    } else {
      json[r'expected_revision'] = null;
    }
      json[r'revision'] = this.revision;
    return json;
  }

  /// Returns a new [RollbackBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static RollbackBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{r'expected_revision'};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return RollbackBody(
        expectedRevision: mapValueOfType<String>(json, r'expected_revision'),
        revision: mapValueOfType<String>(json, r'revision')!,
      );
    }
    return null;
  }

  static List<RollbackBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <RollbackBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = RollbackBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, RollbackBody> mapFromJson(dynamic json) {
    final map = <String, RollbackBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = RollbackBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of RollbackBody-objects as value to a dart map
  static Map<String, List<RollbackBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<RollbackBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = RollbackBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
    'expected_revision',
    'revision',
  };
}

