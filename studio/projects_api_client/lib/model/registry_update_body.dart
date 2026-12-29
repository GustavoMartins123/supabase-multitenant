//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class RegistryUpdateBody {
  /// Returns a new [RegistryUpdateBody] instance.
  RegistryUpdateBody({
    this.allowPrivateNetwork,
    this.authType,
    this.caPem,
    this.clearCaPem = false,
    this.clearToken = false,
    this.enabled,
    this.kind,
    this.name,
    this.registryUrl,
    this.scope,
    this.token,
  });

  bool? allowPrivateNetwork;

  RegistryUpdateBodyAuthTypeEnum? authType;

  String? caPem;

  bool clearCaPem;

  bool clearToken;

  bool? enabled;

  RegistryUpdateBodyKindEnum? kind;

  String? name;

  String? registryUrl;

  String? scope;

  String? token;

  @override
  bool operator ==(Object other) => identical(this, other) || other is RegistryUpdateBody &&
    other.allowPrivateNetwork == allowPrivateNetwork &&
    other.authType == authType &&
    other.caPem == caPem &&
    other.clearCaPem == clearCaPem &&
    other.clearToken == clearToken &&
    other.enabled == enabled &&
    other.kind == kind &&
    other.name == name &&
    other.registryUrl == registryUrl &&
    other.scope == scope &&
    other.token == token;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (allowPrivateNetwork == null ? 0 : allowPrivateNetwork!.hashCode) +
    (authType == null ? 0 : authType!.hashCode) +
    (caPem == null ? 0 : caPem!.hashCode) +
    (clearCaPem.hashCode) +
    (clearToken.hashCode) +
    (enabled == null ? 0 : enabled!.hashCode) +
    (kind == null ? 0 : kind!.hashCode) +
    (name == null ? 0 : name!.hashCode) +
    (registryUrl == null ? 0 : registryUrl!.hashCode) +
    (scope == null ? 0 : scope!.hashCode) +
    (token == null ? 0 : token!.hashCode);

  @override
  String toString() => 'RegistryUpdateBody[allowPrivateNetwork=$allowPrivateNetwork, authType=$authType, caPem=$caPem, clearCaPem=$clearCaPem, clearToken=$clearToken, enabled=$enabled, kind=$kind, name=$name, registryUrl=$registryUrl, scope=$scope, token=$token]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
    if (this.allowPrivateNetwork != null) {
      json[r'allow_private_network'] = this.allowPrivateNetwork;
    } else {
      json[r'allow_private_network'] = null;
    }
    if (this.authType != null) {
      json[r'auth_type'] = this.authType;
    } else {
      json[r'auth_type'] = null;
    }
    if (this.caPem != null) {
      json[r'ca_pem'] = this.caPem;
    } else {
      json[r'ca_pem'] = null;
    }
      json[r'clear_ca_pem'] = this.clearCaPem;
      json[r'clear_token'] = this.clearToken;
    if (this.enabled != null) {
      json[r'enabled'] = this.enabled;
    } else {
      json[r'enabled'] = null;
    }
    if (this.kind != null) {
      json[r'kind'] = this.kind;
    } else {
      json[r'kind'] = null;
    }
    if (this.name != null) {
      json[r'name'] = this.name;
    } else {
      json[r'name'] = null;
    }
    if (this.registryUrl != null) {
      json[r'registry_url'] = this.registryUrl;
    } else {
      json[r'registry_url'] = null;
    }
    if (this.scope != null) {
      json[r'scope'] = this.scope;
    } else {
      json[r'scope'] = null;
    }
    if (this.token != null) {
      json[r'token'] = this.token;
    } else {
      json[r'token'] = null;
    }
    return json;
  }

  /// Returns a new [RegistryUpdateBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static RegistryUpdateBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{r'allow_private_network', r'auth_type', r'ca_pem', r'enabled', r'kind', r'name', r'registry_url', r'scope', r'token'};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return RegistryUpdateBody(
        allowPrivateNetwork: mapValueOfType<bool>(json, r'allow_private_network'),
        authType: RegistryUpdateBodyAuthTypeEnum.fromJson(json[r'auth_type']),
        caPem: mapValueOfType<String>(json, r'ca_pem'),
        clearCaPem: mapValueOfType<bool>(json, r'clear_ca_pem') ?? false,
        clearToken: mapValueOfType<bool>(json, r'clear_token') ?? false,
        enabled: mapValueOfType<bool>(json, r'enabled'),
        kind: RegistryUpdateBodyKindEnum.fromJson(json[r'kind']),
        name: mapValueOfType<String>(json, r'name'),
        registryUrl: mapValueOfType<String>(json, r'registry_url'),
        scope: mapValueOfType<String>(json, r'scope'),
        token: mapValueOfType<String>(json, r'token'),
      );
    }
    return null;
  }

  static List<RegistryUpdateBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <RegistryUpdateBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = RegistryUpdateBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, RegistryUpdateBody> mapFromJson(dynamic json) {
    final map = <String, RegistryUpdateBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = RegistryUpdateBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of RegistryUpdateBody-objects as value to a dart map
  static Map<String, List<RegistryUpdateBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<RegistryUpdateBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = RegistryUpdateBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
  };
}


class RegistryUpdateBodyAuthTypeEnum {
  /// Instantiate a new enum with the provided [value].
  const RegistryUpdateBodyAuthTypeEnum._(this.value);

  /// The underlying value of this enum member.
  final String value;

  @override
  String toString() => value;

  String toJson() => value;

  static const none = RegistryUpdateBodyAuthTypeEnum._(r'none');
  static const bearer = RegistryUpdateBodyAuthTypeEnum._(r'bearer');
  static const basic = RegistryUpdateBodyAuthTypeEnum._(r'basic');

  /// List of all possible values in this [enum][RegistryUpdateBodyAuthTypeEnum].
  static const values = <RegistryUpdateBodyAuthTypeEnum>[
    none,
    bearer,
    basic,
  ];

  static RegistryUpdateBodyAuthTypeEnum? fromJson(dynamic value) => RegistryUpdateBodyAuthTypeEnumTypeTransformer().decode(value);

  static List<RegistryUpdateBodyAuthTypeEnum> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <RegistryUpdateBodyAuthTypeEnum>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = RegistryUpdateBodyAuthTypeEnum.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }
}

/// Transformation class that can [encode] an instance of [RegistryUpdateBodyAuthTypeEnum] to String,
/// and [decode] dynamic data back to [RegistryUpdateBodyAuthTypeEnum].
class RegistryUpdateBodyAuthTypeEnumTypeTransformer {
  factory RegistryUpdateBodyAuthTypeEnumTypeTransformer() => _instance ??= const RegistryUpdateBodyAuthTypeEnumTypeTransformer._();

  const RegistryUpdateBodyAuthTypeEnumTypeTransformer._();

  String encode(RegistryUpdateBodyAuthTypeEnum data) => data.value;

  /// Decodes a [dynamic value][data] to a RegistryUpdateBodyAuthTypeEnum.
  ///
  /// If [allowNull] is true and the [dynamic value][data] cannot be decoded successfully,
  /// then null is returned. However, if [allowNull] is false and the [dynamic value][data]
  /// cannot be decoded successfully, then an [UnimplementedError] is thrown.
  ///
  /// The [allowNull] is very handy when an API changes and a new enum value is added or removed,
  /// and users are still using an old app with the old code.
  RegistryUpdateBodyAuthTypeEnum? decode(dynamic data, {bool allowNull = true}) {
    if (data != null) {
      switch (data) {
        case r'none': return RegistryUpdateBodyAuthTypeEnum.none;
        case r'bearer': return RegistryUpdateBodyAuthTypeEnum.bearer;
        case r'basic': return RegistryUpdateBodyAuthTypeEnum.basic;
        default:
          if (!allowNull) {
            throw ArgumentError('Unknown enum value to decode: $data');
          }
      }
    }
    return null;
  }

  /// Singleton [RegistryUpdateBodyAuthTypeEnumTypeTransformer] instance.
  static RegistryUpdateBodyAuthTypeEnumTypeTransformer? _instance;
}



class RegistryUpdateBodyKindEnum {
  /// Instantiate a new enum with the provided [value].
  const RegistryUpdateBodyKindEnum._(this.value);

  /// The underlying value of this enum member.
  final String value;

  @override
  String toString() => value;

  String toJson() => value;

  static const npm = RegistryUpdateBodyKindEnum._(r'npm');
  static const jsr = RegistryUpdateBodyKindEnum._(r'jsr');

  /// List of all possible values in this [enum][RegistryUpdateBodyKindEnum].
  static const values = <RegistryUpdateBodyKindEnum>[
    npm,
    jsr,
  ];

  static RegistryUpdateBodyKindEnum? fromJson(dynamic value) => RegistryUpdateBodyKindEnumTypeTransformer().decode(value);

  static List<RegistryUpdateBodyKindEnum> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <RegistryUpdateBodyKindEnum>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = RegistryUpdateBodyKindEnum.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }
}

/// Transformation class that can [encode] an instance of [RegistryUpdateBodyKindEnum] to String,
/// and [decode] dynamic data back to [RegistryUpdateBodyKindEnum].
class RegistryUpdateBodyKindEnumTypeTransformer {
  factory RegistryUpdateBodyKindEnumTypeTransformer() => _instance ??= const RegistryUpdateBodyKindEnumTypeTransformer._();

  const RegistryUpdateBodyKindEnumTypeTransformer._();

  String encode(RegistryUpdateBodyKindEnum data) => data.value;

  /// Decodes a [dynamic value][data] to a RegistryUpdateBodyKindEnum.
  ///
  /// If [allowNull] is true and the [dynamic value][data] cannot be decoded successfully,
  /// then null is returned. However, if [allowNull] is false and the [dynamic value][data]
  /// cannot be decoded successfully, then an [UnimplementedError] is thrown.
  ///
  /// The [allowNull] is very handy when an API changes and a new enum value is added or removed,
  /// and users are still using an old app with the old code.
  RegistryUpdateBodyKindEnum? decode(dynamic data, {bool allowNull = true}) {
    if (data != null) {
      switch (data) {
        case r'npm': return RegistryUpdateBodyKindEnum.npm;
        case r'jsr': return RegistryUpdateBodyKindEnum.jsr;
        default:
          if (!allowNull) {
            throw ArgumentError('Unknown enum value to decode: $data');
          }
      }
    }
    return null;
  }

  /// Singleton [RegistryUpdateBodyKindEnumTypeTransformer] instance.
  static RegistryUpdateBodyKindEnumTypeTransformer? _instance;
}


