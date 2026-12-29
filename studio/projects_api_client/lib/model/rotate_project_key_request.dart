//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class RotateProjectKeyRequest {
  /// Returns a new [RotateProjectKeyRequest] instance.
  RotateProjectKeyRequest({
    this.rotateJwtSecret = false,
  });

  bool rotateJwtSecret;

  @override
  bool operator ==(Object other) => identical(this, other) || other is RotateProjectKeyRequest &&
    other.rotateJwtSecret == rotateJwtSecret;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (rotateJwtSecret.hashCode);

  @override
  String toString() => 'RotateProjectKeyRequest[rotateJwtSecret=$rotateJwtSecret]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
      json[r'rotate_jwt_secret'] = this.rotateJwtSecret;
    return json;
  }

  /// Returns a new [RotateProjectKeyRequest] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static RotateProjectKeyRequest? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return RotateProjectKeyRequest(
        rotateJwtSecret: mapValueOfType<bool>(json, r'rotate_jwt_secret') ?? false,
      );
    }
    return null;
  }

  static List<RotateProjectKeyRequest> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <RotateProjectKeyRequest>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = RotateProjectKeyRequest.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, RotateProjectKeyRequest> mapFromJson(dynamic json) {
    final map = <String, RotateProjectKeyRequest>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = RotateProjectKeyRequest.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of RotateProjectKeyRequest-objects as value to a dart map
  static Map<String, List<RotateProjectKeyRequest>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<RotateProjectKeyRequest>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = RotateProjectKeyRequest.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
  };
}

