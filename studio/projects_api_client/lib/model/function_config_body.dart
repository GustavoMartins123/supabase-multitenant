//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class FunctionConfigBody {
  /// Returns a new [FunctionConfigBody] instance.
  FunctionConfigBody({
    required this.verifyJwt,
  });

  bool verifyJwt;

  @override
  bool operator ==(Object other) => identical(this, other) || other is FunctionConfigBody &&
    other.verifyJwt == verifyJwt;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (verifyJwt.hashCode);

  @override
  String toString() => 'FunctionConfigBody[verifyJwt=$verifyJwt]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
      json[r'verify_jwt'] = this.verifyJwt;
    return json;
  }

  /// Returns a new [FunctionConfigBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static FunctionConfigBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return FunctionConfigBody(
        verifyJwt: mapValueOfType<bool>(json, r'verify_jwt')!,
      );
    }
    return null;
  }

  static List<FunctionConfigBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <FunctionConfigBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = FunctionConfigBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, FunctionConfigBody> mapFromJson(dynamic json) {
    final map = <String, FunctionConfigBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = FunctionConfigBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of FunctionConfigBody-objects as value to a dart map
  static Map<String, List<FunctionConfigBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<FunctionConfigBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = FunctionConfigBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
    'verify_jwt',
  };
}

