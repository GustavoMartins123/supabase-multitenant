//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class GcBody {
  /// Returns a new [GcBody] instance.
  GcBody({
    this.minAgeSeconds = 3600,
  });

  /// Minimum value: 0
  /// Maximum value: 31536000
  int minAgeSeconds;

  @override
  bool operator ==(Object other) => identical(this, other) || other is GcBody &&
    other.minAgeSeconds == minAgeSeconds;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (minAgeSeconds.hashCode);

  @override
  String toString() => 'GcBody[minAgeSeconds=$minAgeSeconds]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
      json[r'min_age_seconds'] = this.minAgeSeconds;
    return json;
  }

  /// Returns a new [GcBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static GcBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return GcBody(
        minAgeSeconds: mapValueOfType<int>(json, r'min_age_seconds') ?? 3600,
      );
    }
    return null;
  }

  static List<GcBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <GcBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = GcBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, GcBody> mapFromJson(dynamic json) {
    final map = <String, GcBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = GcBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of GcBody-objects as value to a dart map
  static Map<String, List<GcBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<GcBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = GcBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
  };
}

