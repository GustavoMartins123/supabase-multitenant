//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class SecretsUpdateBody {
  /// Returns a new [SecretsUpdateBody] instance.
  SecretsUpdateBody({
    this.secrets = const [],
  });

  List<SecretEntry> secrets;

  @override
  bool operator ==(Object other) => identical(this, other) || other is SecretsUpdateBody &&
    _deepEquality.equals(other.secrets, secrets);

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (secrets.hashCode);

  @override
  String toString() => 'SecretsUpdateBody[secrets=$secrets]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
      json[r'secrets'] = this.secrets;
    return json;
  }

  /// Returns a new [SecretsUpdateBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static SecretsUpdateBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return SecretsUpdateBody(
        secrets: SecretEntry.listFromJson(json[r'secrets']),
      );
    }
    return null;
  }

  static List<SecretsUpdateBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <SecretsUpdateBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = SecretsUpdateBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, SecretsUpdateBody> mapFromJson(dynamic json) {
    final map = <String, SecretsUpdateBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = SecretsUpdateBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of SecretsUpdateBody-objects as value to a dart map
  static Map<String, List<SecretsUpdateBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<SecretsUpdateBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = SecretsUpdateBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
    'secrets',
  };
}

