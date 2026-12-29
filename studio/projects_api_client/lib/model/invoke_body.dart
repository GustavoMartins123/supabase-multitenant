//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class InvokeBody {
  /// Returns a new [InvokeBody] instance.
  InvokeBody({
    this.authMode = 'anon',
    this.body,
    this.headers = const {},
    this.method = 'POST',
    this.path = '/',
  });

  String authMode;

  String? body;

  Map<String, String> headers;

  String method;

  String path;

  @override
  bool operator ==(Object other) => identical(this, other) || other is InvokeBody &&
    other.authMode == authMode &&
    other.body == body &&
    _deepEquality.equals(other.headers, headers) &&
    other.method == method &&
    other.path == path;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (authMode.hashCode) +
    (body == null ? 0 : body!.hashCode) +
    (headers.hashCode) +
    (method.hashCode) +
    (path.hashCode);

  @override
  String toString() => 'InvokeBody[authMode=$authMode, body=$body, headers=$headers, method=$method, path=$path]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
      json[r'auth_mode'] = this.authMode;
    if (this.body != null) {
      json[r'body'] = this.body;
    } else {
      json[r'body'] = null;
    }
      json[r'headers'] = this.headers;
      json[r'method'] = this.method;
      json[r'path'] = this.path;
    return json;
  }

  /// Returns a new [InvokeBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static InvokeBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{r'body'};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return InvokeBody(
        authMode: mapValueOfType<String>(json, r'auth_mode') ?? 'anon',
        body: mapValueOfType<String>(json, r'body'),
        headers: mapCastOfType<String, String>(json, r'headers') ?? const {},
        method: mapValueOfType<String>(json, r'method') ?? 'POST',
        path: mapValueOfType<String>(json, r'path') ?? '/',
      );
    }
    return null;
  }

  static List<InvokeBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <InvokeBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = InvokeBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, InvokeBody> mapFromJson(dynamic json) {
    final map = <String, InvokeBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = InvokeBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of InvokeBody-objects as value to a dart map
  static Map<String, List<InvokeBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<InvokeBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = InvokeBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
  };
}

