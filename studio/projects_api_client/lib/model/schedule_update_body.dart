//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class ScheduleUpdateBody {
  /// Returns a new [ScheduleUpdateBody] instance.
  ScheduleUpdateBody({
    this.authMode,
    this.body,
    this.cron,
    this.enabled,
    this.headers = const {},
    this.method,
    this.name,
    this.path,
    this.timezone,
  });

  ScheduleUpdateBodyAuthModeEnum? authMode;

  String? body;

  String? cron;

  bool? enabled;

  Map<String, String>? headers;

  ScheduleUpdateBodyMethodEnum? method;

  String? name;

  String? path;

  String? timezone;

  @override
  bool operator ==(Object other) => identical(this, other) || other is ScheduleUpdateBody &&
    other.authMode == authMode &&
    other.body == body &&
    other.cron == cron &&
    other.enabled == enabled &&
    _deepEquality.equals(other.headers, headers) &&
    other.method == method &&
    other.name == name &&
    other.path == path &&
    other.timezone == timezone;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (authMode == null ? 0 : authMode!.hashCode) +
    (body == null ? 0 : body!.hashCode) +
    (cron == null ? 0 : cron!.hashCode) +
    (enabled == null ? 0 : enabled!.hashCode) +
    (headers == null ? 0 : headers!.hashCode) +
    (method == null ? 0 : method!.hashCode) +
    (name == null ? 0 : name!.hashCode) +
    (path == null ? 0 : path!.hashCode) +
    (timezone == null ? 0 : timezone!.hashCode);

  @override
  String toString() => 'ScheduleUpdateBody[authMode=$authMode, body=$body, cron=$cron, enabled=$enabled, headers=$headers, method=$method, name=$name, path=$path, timezone=$timezone]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
    if (this.authMode != null) {
      json[r'auth_mode'] = this.authMode;
    } else {
      json[r'auth_mode'] = null;
    }
    if (this.body != null) {
      json[r'body'] = this.body;
    } else {
      json[r'body'] = null;
    }
    if (this.cron != null) {
      json[r'cron'] = this.cron;
    } else {
      json[r'cron'] = null;
    }
    if (this.enabled != null) {
      json[r'enabled'] = this.enabled;
    } else {
      json[r'enabled'] = null;
    }
    if (this.headers != null) {
      json[r'headers'] = this.headers;
    } else {
      json[r'headers'] = null;
    }
    if (this.method != null) {
      json[r'method'] = this.method;
    } else {
      json[r'method'] = null;
    }
    if (this.name != null) {
      json[r'name'] = this.name;
    } else {
      json[r'name'] = null;
    }
    if (this.path != null) {
      json[r'path'] = this.path;
    } else {
      json[r'path'] = null;
    }
    if (this.timezone != null) {
      json[r'timezone'] = this.timezone;
    } else {
      json[r'timezone'] = null;
    }
    return json;
  }

  /// Returns a new [ScheduleUpdateBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static ScheduleUpdateBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{r'auth_mode', r'body', r'cron', r'enabled', r'headers', r'method', r'name', r'path', r'timezone'};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return ScheduleUpdateBody(
        authMode: ScheduleUpdateBodyAuthModeEnum.fromJson(json[r'auth_mode']),
        body: mapValueOfType<String>(json, r'body'),
        cron: mapValueOfType<String>(json, r'cron'),
        enabled: mapValueOfType<bool>(json, r'enabled'),
        headers: mapCastOfType<String, String>(json, r'headers') ?? const {},
        method: ScheduleUpdateBodyMethodEnum.fromJson(json[r'method']),
        name: mapValueOfType<String>(json, r'name'),
        path: mapValueOfType<String>(json, r'path'),
        timezone: mapValueOfType<String>(json, r'timezone'),
      );
    }
    return null;
  }

  static List<ScheduleUpdateBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <ScheduleUpdateBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = ScheduleUpdateBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, ScheduleUpdateBody> mapFromJson(dynamic json) {
    final map = <String, ScheduleUpdateBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = ScheduleUpdateBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of ScheduleUpdateBody-objects as value to a dart map
  static Map<String, List<ScheduleUpdateBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<ScheduleUpdateBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = ScheduleUpdateBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
  };
}


class ScheduleUpdateBodyAuthModeEnum {
  /// Instantiate a new enum with the provided [value].
  const ScheduleUpdateBodyAuthModeEnum._(this.value);

  /// The underlying value of this enum member.
  final String value;

  @override
  String toString() => value;

  String toJson() => value;

  static const anon = ScheduleUpdateBodyAuthModeEnum._(r'anon');
  static const serviceRole = ScheduleUpdateBodyAuthModeEnum._(r'service_role');
  static const none = ScheduleUpdateBodyAuthModeEnum._(r'none');

  /// List of all possible values in this [enum][ScheduleUpdateBodyAuthModeEnum].
  static const values = <ScheduleUpdateBodyAuthModeEnum>[
    anon,
    serviceRole,
    none,
  ];

  static ScheduleUpdateBodyAuthModeEnum? fromJson(dynamic value) => ScheduleUpdateBodyAuthModeEnumTypeTransformer().decode(value);

  static List<ScheduleUpdateBodyAuthModeEnum> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <ScheduleUpdateBodyAuthModeEnum>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = ScheduleUpdateBodyAuthModeEnum.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }
}

/// Transformation class that can [encode] an instance of [ScheduleUpdateBodyAuthModeEnum] to String,
/// and [decode] dynamic data back to [ScheduleUpdateBodyAuthModeEnum].
class ScheduleUpdateBodyAuthModeEnumTypeTransformer {
  factory ScheduleUpdateBodyAuthModeEnumTypeTransformer() => _instance ??= const ScheduleUpdateBodyAuthModeEnumTypeTransformer._();

  const ScheduleUpdateBodyAuthModeEnumTypeTransformer._();

  String encode(ScheduleUpdateBodyAuthModeEnum data) => data.value;

  /// Decodes a [dynamic value][data] to a ScheduleUpdateBodyAuthModeEnum.
  ///
  /// If [allowNull] is true and the [dynamic value][data] cannot be decoded successfully,
  /// then null is returned. However, if [allowNull] is false and the [dynamic value][data]
  /// cannot be decoded successfully, then an [UnimplementedError] is thrown.
  ///
  /// The [allowNull] is very handy when an API changes and a new enum value is added or removed,
  /// and users are still using an old app with the old code.
  ScheduleUpdateBodyAuthModeEnum? decode(dynamic data, {bool allowNull = true}) {
    if (data != null) {
      switch (data) {
        case r'anon': return ScheduleUpdateBodyAuthModeEnum.anon;
        case r'service_role': return ScheduleUpdateBodyAuthModeEnum.serviceRole;
        case r'none': return ScheduleUpdateBodyAuthModeEnum.none;
        default:
          if (!allowNull) {
            throw ArgumentError('Unknown enum value to decode: $data');
          }
      }
    }
    return null;
  }

  /// Singleton [ScheduleUpdateBodyAuthModeEnumTypeTransformer] instance.
  static ScheduleUpdateBodyAuthModeEnumTypeTransformer? _instance;
}



class ScheduleUpdateBodyMethodEnum {
  /// Instantiate a new enum with the provided [value].
  const ScheduleUpdateBodyMethodEnum._(this.value);

  /// The underlying value of this enum member.
  final String value;

  @override
  String toString() => value;

  String toJson() => value;

  static const GET = ScheduleUpdateBodyMethodEnum._(r'GET');
  static const POST = ScheduleUpdateBodyMethodEnum._(r'POST');
  static const PUT = ScheduleUpdateBodyMethodEnum._(r'PUT');
  static const PATCH = ScheduleUpdateBodyMethodEnum._(r'PATCH');
  static const DELETE = ScheduleUpdateBodyMethodEnum._(r'DELETE');

  /// List of all possible values in this [enum][ScheduleUpdateBodyMethodEnum].
  static const values = <ScheduleUpdateBodyMethodEnum>[
    GET,
    POST,
    PUT,
    PATCH,
    DELETE,
  ];

  static ScheduleUpdateBodyMethodEnum? fromJson(dynamic value) => ScheduleUpdateBodyMethodEnumTypeTransformer().decode(value);

  static List<ScheduleUpdateBodyMethodEnum> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <ScheduleUpdateBodyMethodEnum>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = ScheduleUpdateBodyMethodEnum.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }
}

/// Transformation class that can [encode] an instance of [ScheduleUpdateBodyMethodEnum] to String,
/// and [decode] dynamic data back to [ScheduleUpdateBodyMethodEnum].
class ScheduleUpdateBodyMethodEnumTypeTransformer {
  factory ScheduleUpdateBodyMethodEnumTypeTransformer() => _instance ??= const ScheduleUpdateBodyMethodEnumTypeTransformer._();

  const ScheduleUpdateBodyMethodEnumTypeTransformer._();

  String encode(ScheduleUpdateBodyMethodEnum data) => data.value;

  /// Decodes a [dynamic value][data] to a ScheduleUpdateBodyMethodEnum.
  ///
  /// If [allowNull] is true and the [dynamic value][data] cannot be decoded successfully,
  /// then null is returned. However, if [allowNull] is false and the [dynamic value][data]
  /// cannot be decoded successfully, then an [UnimplementedError] is thrown.
  ///
  /// The [allowNull] is very handy when an API changes and a new enum value is added or removed,
  /// and users are still using an old app with the old code.
  ScheduleUpdateBodyMethodEnum? decode(dynamic data, {bool allowNull = true}) {
    if (data != null) {
      switch (data) {
        case r'GET': return ScheduleUpdateBodyMethodEnum.GET;
        case r'POST': return ScheduleUpdateBodyMethodEnum.POST;
        case r'PUT': return ScheduleUpdateBodyMethodEnum.PUT;
        case r'PATCH': return ScheduleUpdateBodyMethodEnum.PATCH;
        case r'DELETE': return ScheduleUpdateBodyMethodEnum.DELETE;
        default:
          if (!allowNull) {
            throw ArgumentError('Unknown enum value to decode: $data');
          }
      }
    }
    return null;
  }

  /// Singleton [ScheduleUpdateBodyMethodEnumTypeTransformer] instance.
  static ScheduleUpdateBodyMethodEnumTypeTransformer? _instance;
}


