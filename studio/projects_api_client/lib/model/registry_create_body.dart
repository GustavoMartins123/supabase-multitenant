//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class RegistryCreateBody {
  /// Returns a new [RegistryCreateBody] instance.
  RegistryCreateBody({
    this.allowPrivateNetwork = false,
    this.authType = const RegistryCreateBodyAuthTypeEnum._('bearer'),
    this.caPem = '',
    this.enabled = true,
    required this.kind,
    required this.name,
    required this.registryUrl,
    this.scope = '',
    this.token,
  });

  bool allowPrivateNetwork;

  RegistryCreateBodyAuthTypeEnum authType;

  String caPem;

  bool enabled;

  RegistryCreateBodyKindEnum kind;

  String name;

  String registryUrl;

  String scope;

  String? token;

  @override
  bool operator ==(Object other) => identical(this, other) || other is RegistryCreateBody &&
    other.allowPrivateNetwork == allowPrivateNetwork &&
    other.authType == authType &&
    other.caPem == caPem &&
    other.enabled == enabled &&
    other.kind == kind &&
    other.name == name &&
    other.registryUrl == registryUrl &&
    other.scope == scope &&
    other.token == token;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (allowPrivateNetwork.hashCode) +
    (authType.hashCode) +
    (caPem.hashCode) +
    (enabled.hashCode) +
    (kind.hashCode) +
    (name.hashCode) +
    (registryUrl.hashCode) +
    (scope.hashCode) +
    (token == null ? 0 : token!.hashCode);

  @override
  String toString() => 'RegistryCreateBody[allowPrivateNetwork=$allowPrivateNetwork, authType=$authType, caPem=$caPem, enabled=$enabled, kind=$kind, name=$name, registryUrl=$registryUrl, scope=$scope, token=$token]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
      json[r'allow_private_network'] = this.allowPrivateNetwork;
      json[r'auth_type'] = this.authType;
      json[r'ca_pem'] = this.caPem;
      json[r'enabled'] = this.enabled;
      json[r'kind'] = this.kind;
      json[r'name'] = this.name;
      json[r'registry_url'] = this.registryUrl;
      json[r'scope'] = this.scope;
    if (this.token != null) {
      json[r'token'] = this.token;
    } else {
      json[r'token'] = null;
    }
    return json;
  }

  /// Returns a new [RegistryCreateBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static RegistryCreateBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{r'token'};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return RegistryCreateBody(
        allowPrivateNetwork: mapValueOfType<bool>(json, r'allow_private_network') ?? false,
        authType: json[r'auth_type'] == null ? const RegistryCreateBodyAuthTypeEnum._('bearer') : (RegistryCreateBodyAuthTypeEnum.fromJson(json[r'auth_type']) ?? (throw const FormatException('Invalid RegistryCreateBodyAuthTypeEnum'))),
        caPem: mapValueOfType<String>(json, r'ca_pem') ?? '',
        enabled: mapValueOfType<bool>(json, r'enabled') ?? true,
        kind: RegistryCreateBodyKindEnum.fromJson(json[r'kind'])!,
        name: mapValueOfType<String>(json, r'name')!,
        registryUrl: mapValueOfType<String>(json, r'registry_url')!,
        scope: mapValueOfType<String>(json, r'scope') ?? '',
        token: mapValueOfType<String>(json, r'token'),
      );
    }
    return null;
  }

  static List<RegistryCreateBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <RegistryCreateBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = RegistryCreateBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, RegistryCreateBody> mapFromJson(dynamic json) {
    final map = <String, RegistryCreateBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = RegistryCreateBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of RegistryCreateBody-objects as value to a dart map
  static Map<String, List<RegistryCreateBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<RegistryCreateBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = RegistryCreateBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
    'kind',
    'name',
    'registry_url',
  };
}


class RegistryCreateBodyAuthTypeEnum {
  /// Instantiate a new enum with the provided [value].
  const RegistryCreateBodyAuthTypeEnum._(this.value);

  /// The underlying value of this enum member.
  final String value;

  @override
  String toString() => value;

  String toJson() => value;

  static const none = RegistryCreateBodyAuthTypeEnum._(r'none');
  static const bearer = RegistryCreateBodyAuthTypeEnum._(r'bearer');
  static const basic = RegistryCreateBodyAuthTypeEnum._(r'basic');

  /// List of all possible values in this [enum][RegistryCreateBodyAuthTypeEnum].
  static const values = <RegistryCreateBodyAuthTypeEnum>[
    none,
    bearer,
    basic,
  ];

  static RegistryCreateBodyAuthTypeEnum? fromJson(dynamic value) => RegistryCreateBodyAuthTypeEnumTypeTransformer().decode(value);

  static List<RegistryCreateBodyAuthTypeEnum> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <RegistryCreateBodyAuthTypeEnum>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = RegistryCreateBodyAuthTypeEnum.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }
}

/// Transformation class that can [encode] an instance of [RegistryCreateBodyAuthTypeEnum] to String,
/// and [decode] dynamic data back to [RegistryCreateBodyAuthTypeEnum].
class RegistryCreateBodyAuthTypeEnumTypeTransformer {
  factory RegistryCreateBodyAuthTypeEnumTypeTransformer() => _instance ??= const RegistryCreateBodyAuthTypeEnumTypeTransformer._();

  const RegistryCreateBodyAuthTypeEnumTypeTransformer._();

  String encode(RegistryCreateBodyAuthTypeEnum data) => data.value;

  /// Decodes a [dynamic value][data] to a RegistryCreateBodyAuthTypeEnum.
  ///
  /// If [allowNull] is true and the [dynamic value][data] cannot be decoded successfully,
  /// then null is returned. However, if [allowNull] is false and the [dynamic value][data]
  /// cannot be decoded successfully, then an [UnimplementedError] is thrown.
  ///
  /// The [allowNull] is very handy when an API changes and a new enum value is added or removed,
  /// and users are still using an old app with the old code.
  RegistryCreateBodyAuthTypeEnum? decode(dynamic data, {bool allowNull = true}) {
    if (data != null) {
      switch (data) {
        case r'none': return RegistryCreateBodyAuthTypeEnum.none;
        case r'bearer': return RegistryCreateBodyAuthTypeEnum.bearer;
        case r'basic': return RegistryCreateBodyAuthTypeEnum.basic;
        default:
          if (!allowNull) {
            throw ArgumentError('Unknown enum value to decode: $data');
          }
      }
    }
    return null;
  }

  /// Singleton [RegistryCreateBodyAuthTypeEnumTypeTransformer] instance.
  static RegistryCreateBodyAuthTypeEnumTypeTransformer? _instance;
}



class RegistryCreateBodyKindEnum {
  /// Instantiate a new enum with the provided [value].
  const RegistryCreateBodyKindEnum._(this.value);

  /// The underlying value of this enum member.
  final String value;

  @override
  String toString() => value;

  String toJson() => value;

  static const npm = RegistryCreateBodyKindEnum._(r'npm');
  static const jsr = RegistryCreateBodyKindEnum._(r'jsr');

  /// List of all possible values in this [enum][RegistryCreateBodyKindEnum].
  static const values = <RegistryCreateBodyKindEnum>[
    npm,
    jsr,
  ];

  static RegistryCreateBodyKindEnum? fromJson(dynamic value) => RegistryCreateBodyKindEnumTypeTransformer().decode(value);

  static List<RegistryCreateBodyKindEnum> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <RegistryCreateBodyKindEnum>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = RegistryCreateBodyKindEnum.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }
}

/// Transformation class that can [encode] an instance of [RegistryCreateBodyKindEnum] to String,
/// and [decode] dynamic data back to [RegistryCreateBodyKindEnum].
class RegistryCreateBodyKindEnumTypeTransformer {
  factory RegistryCreateBodyKindEnumTypeTransformer() => _instance ??= const RegistryCreateBodyKindEnumTypeTransformer._();

  const RegistryCreateBodyKindEnumTypeTransformer._();

  String encode(RegistryCreateBodyKindEnum data) => data.value;

  /// Decodes a [dynamic value][data] to a RegistryCreateBodyKindEnum.
  ///
  /// If [allowNull] is true and the [dynamic value][data] cannot be decoded successfully,
  /// then null is returned. However, if [allowNull] is false and the [dynamic value][data]
  /// cannot be decoded successfully, then an [UnimplementedError] is thrown.
  ///
  /// The [allowNull] is very handy when an API changes and a new enum value is added or removed,
  /// and users are still using an old app with the old code.
  RegistryCreateBodyKindEnum? decode(dynamic data, {bool allowNull = true}) {
    if (data != null) {
      switch (data) {
        case r'npm': return RegistryCreateBodyKindEnum.npm;
        case r'jsr': return RegistryCreateBodyKindEnum.jsr;
        default:
          if (!allowNull) {
            throw ArgumentError('Unknown enum value to decode: $data');
          }
      }
    }
    return null;
  }

  /// Singleton [RegistryCreateBodyKindEnumTypeTransformer] instance.
  static RegistryCreateBodyKindEnumTypeTransformer? _instance;
}


