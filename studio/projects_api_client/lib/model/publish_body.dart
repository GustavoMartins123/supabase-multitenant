//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;

class PublishBody {
  /// Returns a new [PublishBody] instance.
  PublishBody({
    required this.expectedPublishedRevision,
    required this.revision,
  });

  String? expectedPublishedRevision;

  String revision;

  @override
  bool operator ==(Object other) => identical(this, other) || other is PublishBody &&
    other.expectedPublishedRevision == expectedPublishedRevision &&
    other.revision == revision;

  @override
  int get hashCode =>
    // ignore: unnecessary_parenthesis
    (expectedPublishedRevision == null ? 0 : expectedPublishedRevision!.hashCode) +
    (revision.hashCode);

  @override
  String toString() => 'PublishBody[expectedPublishedRevision=$expectedPublishedRevision, revision=$revision]';

  Map<String, dynamic> toJson() {
    final json = <String, dynamic>{};
    if (this.expectedPublishedRevision != null) {
      json[r'expected_published_revision'] = this.expectedPublishedRevision;
    } else {
      json[r'expected_published_revision'] = null;
    }
      json[r'revision'] = this.revision;
    return json;
  }

  /// Returns a new [PublishBody] instance and imports its values from
  /// [value] if it's a [Map], null otherwise.
  // ignore: prefer_constructors_over_static_methods
  static PublishBody? fromJson(dynamic value) {
    if (value is Map) {
      final json = value.cast<String, dynamic>();

      const nullableKeys = <String>{r'expected_published_revision'};
      for (final key in requiredKeys) {
        if (!json.containsKey(key) || (json[key] == null && !nullableKeys.contains(key))) {
          throw FormatException('Invalid required field: $key');
        }
      }

      return PublishBody(
        expectedPublishedRevision: mapValueOfType<String>(json, r'expected_published_revision'),
        revision: mapValueOfType<String>(json, r'revision')!,
      );
    }
    return null;
  }

  static List<PublishBody> listFromJson(dynamic json, {bool growable = false,}) {
    final result = <PublishBody>[];
    if (json is List && json.isNotEmpty) {
      for (final row in json) {
        final value = PublishBody.fromJson(row);
        if (value != null) {
          result.add(value);
        }
      }
    }
    return result.toList(growable: growable);
  }

  static Map<String, PublishBody> mapFromJson(dynamic json) {
    final map = <String, PublishBody>{};
    if (json is Map && json.isNotEmpty) {
      json = json.cast<String, dynamic>(); // ignore: parameter_assignments
      for (final entry in json.entries) {
        final value = PublishBody.fromJson(entry.value);
        if (value != null) {
          map[entry.key] = value;
        }
      }
    }
    return map;
  }

  // maps a json object with a list of PublishBody-objects as value to a dart map
  static Map<String, List<PublishBody>> mapListFromJson(dynamic json, {bool growable = false,}) {
    final map = <String, List<PublishBody>>{};
    if (json is Map && json.isNotEmpty) {
      // ignore: parameter_assignments
      json = json.cast<String, dynamic>();
      for (final entry in json.entries) {
        map[entry.key] = PublishBody.listFromJson(entry.value, growable: growable,);
      }
    }
    return map;
  }

  /// The list of required keys that must be present in a JSON.
  static const requiredKeys = <String>{
    'expected_published_revision',
    'revision',
  };
}

