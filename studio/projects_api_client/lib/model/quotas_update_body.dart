//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class QuotasUpdateBody {
  /// Returns a new [QuotasUpdateBody] instance.
  QuotasUpdateBody({
    this.alertThresholdPct,
    this.maxBytes,
    this.maxConcurrentProject,
    this.maxFiles,
    this.maxFunctions,
    this.maxSecrets,
    this.maxSecretsTotalBytes,
    this.memoryLimitMb,
    this.resetDefaults = false,
    this.workerTimeoutMs,
  });

  int? alertThresholdPct;

  int? maxBytes;

  int? maxConcurrentProject;

  int? maxFiles;

  int? maxFunctions;

  int? maxSecrets;

  int? maxSecretsTotalBytes;

  int? memoryLimitMb;

  bool resetDefaults;

  int? workerTimeoutMs;

  @override
  bool operator ==(Object other) => identical(this, other) || other is QuotasUpdateBody &&
    other.alertThresholdPct == alertThresholdPct &&
    other.maxBytes == maxBytes &&
    other.maxConcurrentProject == maxConcurrentProject &&
    other.maxFiles == maxFiles &&
    other.maxFunctions == maxFunctions &&
    other.maxSecrets == maxSecrets &&
    other.maxSecretsTotalBytes == maxSecretsTotalBytes &&
    other.memoryLimitMb == memoryLimitMb &&
    other.resetDefaults == resetDefaults &&
    other.workerTimeoutMs == workerTimeoutMs;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (alertThresholdPct == null ? 0 : alertThresholdPct!.hashCode) +
    (maxBytes == null ? 0 : maxBytes!.hashCode) +
    (maxConcurrentProject == null ? 0 : maxConcurrentProject!.hashCode) +
    (maxFiles == null ? 0 : maxFiles!.hashCode) +
    (maxFunctions == null ? 0 : maxFunctions!.hashCode) +
    (maxSecrets == null ? 0 : maxSecrets!.hashCode) +
    (maxSecretsTotalBytes == null ? 0 : maxSecretsTotalBytes!.hashCode) +
    (memoryLimitMb == null ? 0 : memoryLimitMb!.hashCode) +
    (resetDefaults.hashCode) +
    (workerTimeoutMs == null ? 0 : workerTimeoutMs!.hashCode);

  @override
  String toString() => 'QuotasUpdateBody[alertThresholdPct=$alertThresholdPct, maxBytes=$maxBytes, maxConcurrentProject=$maxConcurrentProject, maxFiles=$maxFiles, maxFunctions=$maxFunctions, maxSecrets=$maxSecrets, maxSecretsTotalBytes=$maxSecretsTotalBytes, memoryLimitMb=$memoryLimitMb, resetDefaults=$resetDefaults, workerTimeoutMs=$workerTimeoutMs]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
    if (this.alertThresholdPct != null) {
      json[r'alert_threshold_pct'] = this.alertThresholdPct;
    } else {
      json[r'alert_threshold_pct'] = null;
    }
    if (this.maxBytes != null) {
      json[r'max_bytes'] = this.maxBytes;
    } else {
      json[r'max_bytes'] = null;
    }
    if (this.maxConcurrentProject != null) {
      json[r'max_concurrent_project'] = this.maxConcurrentProject;
    } else {
      json[r'max_concurrent_project'] = null;
    }
    if (this.maxFiles != null) {
      json[r'max_files'] = this.maxFiles;
    } else {
      json[r'max_files'] = null;
    }
    if (this.maxFunctions != null) {
      json[r'max_functions'] = this.maxFunctions;
    } else {
      json[r'max_functions'] = null;
    }
    if (this.maxSecrets != null) {
      json[r'max_secrets'] = this.maxSecrets;
    } else {
      json[r'max_secrets'] = null;
    }
    if (this.maxSecretsTotalBytes != null) {
      json[r'max_secrets_total_bytes'] = this.maxSecretsTotalBytes;
    } else {
      json[r'max_secrets_total_bytes'] = null;
    }
    if (this.memoryLimitMb != null) {
      json[r'memory_limit_mb'] = this.memoryLimitMb;
    } else {
      json[r'memory_limit_mb'] = null;
    }
      json[r'reset_defaults'] = this.resetDefaults;
    if (this.workerTimeoutMs != null) {
      json[r'worker_timeout_ms'] = this.workerTimeoutMs;
    } else {
      json[r'worker_timeout_ms'] = null;
    }
    return json;
  }

  /// Returns a new [QuotasUpdateBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static QuotasUpdateBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{r'alert_threshold_pct', r'max_bytes', r'max_concurrent_project', r'max_files', r'max_functions', r'max_secrets', r'max_secrets_total_bytes', r'memory_limit_mb', r'worker_timeout_ms'};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return QuotasUpdateBody(
        alertThresholdPct: mapValueOfType<int>(json, r'alert_threshold_pct'),
        maxBytes: mapValueOfType<int>(json, r'max_bytes'),
        maxConcurrentProject: mapValueOfType<int>(json, r'max_concurrent_project'),
        maxFiles: mapValueOfType<int>(json, r'max_files'),
        maxFunctions: mapValueOfType<int>(json, r'max_functions'),
        maxSecrets: mapValueOfType<int>(json, r'max_secrets'),
        maxSecretsTotalBytes: mapValueOfType<int>(json, r'max_secrets_total_bytes'),
        memoryLimitMb: mapValueOfType<int>(json, r'memory_limit_mb'),
        resetDefaults: mapValueOfType<bool>(json, r'reset_defaults') ?? false,
        workerTimeoutMs: mapValueOfType<int>(json, r'worker_timeout_ms'),
      );
    }
    return null;
  }

  static List<QuotasUpdateBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <QuotasUpdateBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = QuotasUpdateBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, QuotasUpdateBody> mapFromJson(dynamic json) {
    final map = <String, QuotasUpdateBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = QuotasUpdateBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of QuotasUpdateBody-objects as value to a dart map
  static Map<String, List<QuotasUpdateBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<QuotasUpdateBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = QuotasUpdateBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
  };
}

