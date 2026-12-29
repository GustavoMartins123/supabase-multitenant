//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class ScheduleCreateBody {
  /// Returns a new [ScheduleCreateBody] instance.
  ScheduleCreateBody({
    this.authMode = const ScheduleCreateBodyAuthModeEnum._('service_role'),
    this.body = '',
    required this.cron,
    this.enabled = true,
    this.headers = const {},
    this.method = const ScheduleCreateBodyMethodEnum._('POST'),
    required this.name,
    this.path = '/',
    this.timezone = 'UTC',
  });

  ScheduleCreateBodyAuthModeEnum authMode;

  String body;

  String cron;

  bool enabled;

  Map<String, String> headers;

  ScheduleCreateBodyMethodEnum method;

  String name;

  String path;

  String timezone;

  @override
  bool operator ==(Object other) => identical(this, other) || other is ScheduleCreateBody &&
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
    (authMode.hashCode) +
    (body.hashCode) +
    (cron.hashCode) +
    (enabled.hashCode) +
    (headers.hashCode) +
    (method.hashCode) +
    (name.hashCode) +
    (path.hashCode) +
    (timezone.hashCode);

  @override
  String toString() => 'ScheduleCreateBody[authMode=$authMode, body=$body, cron=$cron, enabled=$enabled, headers=$headers, method=$method, name=$name, path=$path, timezone=$timezone]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
      json[r'auth_mode'] = this.authMode;
      json[r'body'] = this.body;
      json[r'cron'] = this.cron;
      json[r'enabled'] = this.enabled;
      json[r'headers'] = this.headers;
      json[r'method'] = this.method;
      json[r'name'] = this.name;
      json[r'path'] = this.path;
      json[r'timezone'] = this.timezone;
    return json;
  }

  /// Returns a new [ScheduleCreateBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static ScheduleCreateBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return ScheduleCreateBody(
        authMode: json[r'auth_mode'] == null ? const ScheduleCreateBodyAuthModeEnum._('service_role') : (ScheduleCreateBodyAuthModeEnum.fromJson(json[r'auth_mode']) ?? (throw const FormatException('Invalid ScheduleCreateBodyAuthModeEnum'))),
        body: mapValueOfType<String>(json, r'body') ?? '',
        cron: mapValueOfType<String>(json, r'cron')!,
        enabled: mapValueOfType<bool>(json, r'enabled') ?? true,
        headers: mapCastOfType<String, String>(json, r'headers') ?? const {},
        method: json[r'method'] == null ? const ScheduleCreateBodyMethodEnum._('POST') : (ScheduleCreateBodyMethodEnum.fromJson(json[r'method']) ?? (throw const FormatException('Invalid ScheduleCreateBodyMethodEnum'))),
        name: mapValueOfType<String>(json, r'name')!,
        path: mapValueOfType<String>(json, r'path') ?? '/',
        timezone: mapValueOfType<String>(json, r'timezone') ?? 'UTC',
      );
    }
    return null;
  }

  static List<ScheduleCreateBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <ScheduleCreateBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = ScheduleCreateBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, ScheduleCreateBody> mapFromJson(dynamic json) {
    final map = <String, ScheduleCreateBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = ScheduleCreateBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of ScheduleCreateBody-objects as value to a dart map
  static Map<String, List<ScheduleCreateBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<ScheduleCreateBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = ScheduleCreateBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
    'cron',
    'name',
  };
}


class ScheduleCreateBodyAuthModeEnum {
  /// Instantiate a new enum with the provided [value].
  const ScheduleCreateBodyAuthModeEnum._(this.value);

  /// The underlying value of this enum member.
  final String value;

  @override
  String toString() => value;

  String toJson() => value;

  static const anon = ScheduleCreateBodyAuthModeEnum._(r'anon');
  static const serviceRole = ScheduleCreateBodyAuthModeEnum._(r'service_role');
  static const none = ScheduleCreateBodyAuthModeEnum._(r'none');

  /// List of all possible values in this [enum][ScheduleCreateBodyAuthModeEnum].
  static const values = <ScheduleCreateBodyAuthModeEnum>[
    anon,
    serviceRole,
    none,
  ];

  static ScheduleCreateBodyAuthModeEnum? fromJson(dynamic value) => ScheduleCreateBodyAuthModeEnumTypeTransformer().decode(value);

  static List<ScheduleCreateBodyAuthModeEnum> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <ScheduleCreateBodyAuthModeEnum>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = ScheduleCreateBodyAuthModeEnum.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }
}

/// Transformation class that can [encode] an instance of [ScheduleCreateBodyAuthModeEnum] to String,
/// and [decode] dynamic data back to [ScheduleCreateBodyAuthModeEnum].
class ScheduleCreateBodyAuthModeEnumTypeTransformer {
  factory ScheduleCreateBodyAuthModeEnumTypeTransformer() => _instance ??= const ScheduleCreateBodyAuthModeEnumTypeTransformer._();

  const ScheduleCreateBodyAuthModeEnumTypeTransformer._();

  String encode(ScheduleCreateBodyAuthModeEnum data) => data.value;

  /// Decodes a [dynamic value][data] to a ScheduleCreateBodyAuthModeEnum.
  ///
  /// If [allowNull] is true and the [dynamic value][data] cannot be decoded successfully,
  /// then null is returned. However, if [allowNull] is false and the [dynamic value][data]
  /// cannot be decoded successfully, then an [UnimplementedError] is thrown.
  ///
  /// The [allowNull] is very handy when an API changes and a new enum value is added or removed,
  /// and users are still using an old app with the old code.
  ScheduleCreateBodyAuthModeEnum? decode(dynamic data, {bool allowNull = true}) {
    if (data != null) {
      switch (data) {
        case r'anon': return ScheduleCreateBodyAuthModeEnum.anon;
        case r'service_role': return ScheduleCreateBodyAuthModeEnum.serviceRole;
        case r'none': return ScheduleCreateBodyAuthModeEnum.none;
        default:
          if (!allowNull) {
            throw ArgumentError('Unknown enum value to decode: $data');
          }
      }
    }
    return null;
  }

  /// Singleton [ScheduleCreateBodyAuthModeEnumTypeTransformer] instance.
  static ScheduleCreateBodyAuthModeEnumTypeTransformer? _instance;
}



class ScheduleCreateBodyMethodEnum {
  /// Instantiate a new enum with the provided [value].
  const ScheduleCreateBodyMethodEnum._(this.value);

  /// The underlying value of this enum member.
  final String value;

  @override
  String toString() => value;

  String toJson() => value;

  static const GET = ScheduleCreateBodyMethodEnum._(r'GET');
  static const POST = ScheduleCreateBodyMethodEnum._(r'POST');
  static const PUT = ScheduleCreateBodyMethodEnum._(r'PUT');
  static const PATCH = ScheduleCreateBodyMethodEnum._(r'PATCH');
  static const DELETE = ScheduleCreateBodyMethodEnum._(r'DELETE');

  /// List of all possible values in this [enum][ScheduleCreateBodyMethodEnum].
  static const values = <ScheduleCreateBodyMethodEnum>[
    GET,
    POST,
    PUT,
    PATCH,
    DELETE,
  ];

  static ScheduleCreateBodyMethodEnum? fromJson(dynamic value) => ScheduleCreateBodyMethodEnumTypeTransformer().decode(value);

  static List<ScheduleCreateBodyMethodEnum> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <ScheduleCreateBodyMethodEnum>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = ScheduleCreateBodyMethodEnum.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }
}

/// Transformation class that can [encode] an instance of [ScheduleCreateBodyMethodEnum] to String,
/// and [decode] dynamic data back to [ScheduleCreateBodyMethodEnum].
class ScheduleCreateBodyMethodEnumTypeTransformer {
  factory ScheduleCreateBodyMethodEnumTypeTransformer() => _instance ??= const ScheduleCreateBodyMethodEnumTypeTransformer._();

  const ScheduleCreateBodyMethodEnumTypeTransformer._();

  String encode(ScheduleCreateBodyMethodEnum data) => data.value;

  /// Decodes a [dynamic value][data] to a ScheduleCreateBodyMethodEnum.
  ///
  /// If [allowNull] is true and the [dynamic value][data] cannot be decoded successfully,
  /// then null is returned. However, if [allowNull] is false and the [dynamic value][data]
  /// cannot be decoded successfully, then an [UnimplementedError] is thrown.
  ///
  /// The [allowNull] is very handy when an API changes and a new enum value is added or removed,
  /// and users are still using an old app with the old code.
  ScheduleCreateBodyMethodEnum? decode(dynamic data, {bool allowNull = true}) {
    if (data != null) {
      switch (data) {
        case r'GET': return ScheduleCreateBodyMethodEnum.GET;
        case r'POST': return ScheduleCreateBodyMethodEnum.POST;
        case r'PUT': return ScheduleCreateBodyMethodEnum.PUT;
        case r'PATCH': return ScheduleCreateBodyMethodEnum.PATCH;
        case r'DELETE': return ScheduleCreateBodyMethodEnum.DELETE;
        default:
          if (!allowNull) {
            throw ArgumentError('Unknown enum value to decode: $data');
          }
      }
    }
    return null;
  }

  /// Singleton [ScheduleCreateBodyMethodEnumTypeTransformer] instance.
  static ScheduleCreateBodyMethodEnumTypeTransformer? _instance;
}


