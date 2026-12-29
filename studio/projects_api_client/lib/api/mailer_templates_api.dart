//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;


class MailerTemplatesApi {
  MailerTemplatesApi([ApiClient? apiClient]) : apiClient = apiClient ?? defaultApiClient;

  final ApiClient apiClient;

  /// Delete Template
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Response> deleteTemplateApiProjectsProjectRefMailerTemplatesKindDeleteWithHttpInfo(String projectRef, String kind,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{project_ref}/mailer-templates/{kind}'
      .replaceAll('{project_ref}', projectRef)
      .replaceAll('{kind}', kind);

    // ignore: prefer_final_locals
    Object? postBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>[];


    return apiClient.invokeAPI(
      path,
      'DELETE',
      queryParams,
      postBody,
      headerParams,
      formParams,
      contentTypes.isEmpty ? null : contentTypes.first,
    );
  }

  /// Delete Template
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Object?> deleteTemplateApiProjectsProjectRefMailerTemplatesKindDelete(String projectRef, String kind,) async {
    final response = await deleteTemplateApiProjectsProjectRefMailerTemplatesKindDeleteWithHttpInfo(projectRef, kind,);
    if (response.statusCode >= HttpStatus.badRequest) {
      throw ApiException(response.statusCode, await _decodeBodyBytes(response));
    }
    // When a remote server returns no body with a status of 204, we shall not decode it.
    // At the time of writing this, `dart:convert` will throw an "Unexpected end of input"
    // FormatException when trying to decode an empty string.
    if (response.body.isNotEmpty && response.statusCode != HttpStatus.noContent) {
      return await apiClient.deserializeAsync(await _decodeBodyBytes(response), 'Object',) as Object;

    }
    return null;
  }

  /// History
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Response> historyApiProjectsProjectRefMailerTemplatesKindHistoryGetWithHttpInfo(String projectRef, String kind,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{project_ref}/mailer-templates/{kind}/history'
      .replaceAll('{project_ref}', projectRef)
      .replaceAll('{kind}', kind);

    // ignore: prefer_final_locals
    Object? postBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>[];


    return apiClient.invokeAPI(
      path,
      'GET',
      queryParams,
      postBody,
      headerParams,
      formParams,
      contentTypes.isEmpty ? null : contentTypes.first,
    );
  }

  /// History
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Object?> historyApiProjectsProjectRefMailerTemplatesKindHistoryGet(String projectRef, String kind,) async {
    final response = await historyApiProjectsProjectRefMailerTemplatesKindHistoryGetWithHttpInfo(projectRef, kind,);
    if (response.statusCode >= HttpStatus.badRequest) {
      throw ApiException(response.statusCode, await _decodeBodyBytes(response));
    }
    // When a remote server returns no body with a status of 204, we shall not decode it.
    // At the time of writing this, `dart:convert` will throw an "Unexpected end of input"
    // FormatException when trying to decode an empty string.
    if (response.body.isNotEmpty && response.statusCode != HttpStatus.noContent) {
      return await apiClient.deserializeAsync(await _decodeBodyBytes(response), 'Object',) as Object;

    }
    return null;
  }

  /// History Version
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  ///
  /// * [int] version (required):
  Future<Response> historyVersionApiProjectsProjectRefMailerTemplatesKindHistoryVersionGetWithHttpInfo(String projectRef, String kind, int version,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{project_ref}/mailer-templates/{kind}/history/{version}'
      .replaceAll('{project_ref}', projectRef)
      .replaceAll('{kind}', kind)
      .replaceAll('{version}', version.toString());

    // ignore: prefer_final_locals
    Object? postBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>[];


    return apiClient.invokeAPI(
      path,
      'GET',
      queryParams,
      postBody,
      headerParams,
      formParams,
      contentTypes.isEmpty ? null : contentTypes.first,
    );
  }

  /// History Version
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  ///
  /// * [int] version (required):
  Future<Object?> historyVersionApiProjectsProjectRefMailerTemplatesKindHistoryVersionGet(String projectRef, String kind, int version,) async {
    final response = await historyVersionApiProjectsProjectRefMailerTemplatesKindHistoryVersionGetWithHttpInfo(projectRef, kind, version,);
    if (response.statusCode >= HttpStatus.badRequest) {
      throw ApiException(response.statusCode, await _decodeBodyBytes(response));
    }
    // When a remote server returns no body with a status of 204, we shall not decode it.
    // At the time of writing this, `dart:convert` will throw an "Unexpected end of input"
    // FormatException when trying to decode an empty string.
    if (response.body.isNotEmpty && response.statusCode != HttpStatus.noContent) {
      return await apiClient.deserializeAsync(await _decodeBodyBytes(response), 'Object',) as Object;

    }
    return null;
  }

  /// List Templates
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  Future<Response> listTemplatesApiProjectsProjectRefMailerTemplatesGetWithHttpInfo(String projectRef,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{project_ref}/mailer-templates'
      .replaceAll('{project_ref}', projectRef);

    // ignore: prefer_final_locals
    Object? postBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>[];


    return apiClient.invokeAPI(
      path,
      'GET',
      queryParams,
      postBody,
      headerParams,
      formParams,
      contentTypes.isEmpty ? null : contentTypes.first,
    );
  }

  /// List Templates
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  Future<Object?> listTemplatesApiProjectsProjectRefMailerTemplatesGet(String projectRef,) async {
    final response = await listTemplatesApiProjectsProjectRefMailerTemplatesGetWithHttpInfo(projectRef,);
    if (response.statusCode >= HttpStatus.badRequest) {
      throw ApiException(response.statusCode, await _decodeBodyBytes(response));
    }
    // When a remote server returns no body with a status of 204, we shall not decode it.
    // At the time of writing this, `dart:convert` will throw an "Unexpected end of input"
    // FormatException when trying to decode an empty string.
    if (response.body.isNotEmpty && response.statusCode != HttpStatus.noContent) {
      return await apiClient.deserializeAsync(await _decodeBodyBytes(response), 'Object',) as Object;

    }
    return null;
  }

  /// Preview
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Response> previewApiProjectsProjectRefMailerTemplatesKindPreviewPostWithHttpInfo(String projectRef, String kind,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{project_ref}/mailer-templates/{kind}/preview'
      .replaceAll('{project_ref}', projectRef)
      .replaceAll('{kind}', kind);

    // ignore: prefer_final_locals
    Object? postBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>[];


    return apiClient.invokeAPI(
      path,
      'POST',
      queryParams,
      postBody,
      headerParams,
      formParams,
      contentTypes.isEmpty ? null : contentTypes.first,
    );
  }

  /// Preview
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Object?> previewApiProjectsProjectRefMailerTemplatesKindPreviewPost(String projectRef, String kind,) async {
    final response = await previewApiProjectsProjectRefMailerTemplatesKindPreviewPostWithHttpInfo(projectRef, kind,);
    if (response.statusCode >= HttpStatus.badRequest) {
      throw ApiException(response.statusCode, await _decodeBodyBytes(response));
    }
    // When a remote server returns no body with a status of 204, we shall not decode it.
    // At the time of writing this, `dart:convert` will throw an "Unexpected end of input"
    // FormatException when trying to decode an empty string.
    if (response.body.isNotEmpty && response.statusCode != HttpStatus.noContent) {
      return await apiClient.deserializeAsync(await _decodeBodyBytes(response), 'Object',) as Object;

    }
    return null;
  }

  /// Publish
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Response> publishApiProjectsProjectRefMailerTemplatesKindPublishPostWithHttpInfo(String projectRef, String kind,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{project_ref}/mailer-templates/{kind}/publish'
      .replaceAll('{project_ref}', projectRef)
      .replaceAll('{kind}', kind);

    // ignore: prefer_final_locals
    Object? postBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>[];


    return apiClient.invokeAPI(
      path,
      'POST',
      queryParams,
      postBody,
      headerParams,
      formParams,
      contentTypes.isEmpty ? null : contentTypes.first,
    );
  }

  /// Publish
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Object?> publishApiProjectsProjectRefMailerTemplatesKindPublishPost(String projectRef, String kind,) async {
    final response = await publishApiProjectsProjectRefMailerTemplatesKindPublishPostWithHttpInfo(projectRef, kind,);
    if (response.statusCode >= HttpStatus.badRequest) {
      throw ApiException(response.statusCode, await _decodeBodyBytes(response));
    }
    // When a remote server returns no body with a status of 204, we shall not decode it.
    // At the time of writing this, `dart:convert` will throw an "Unexpected end of input"
    // FormatException when trying to decode an empty string.
    if (response.body.isNotEmpty && response.statusCode != HttpStatus.noContent) {
      return await apiClient.deserializeAsync(await _decodeBodyBytes(response), 'Object',) as Object;

    }
    return null;
  }

  /// Save Template
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Response> saveTemplateApiProjectsProjectRefMailerTemplatesKindPutWithHttpInfo(String projectRef, String kind,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{project_ref}/mailer-templates/{kind}'
      .replaceAll('{project_ref}', projectRef)
      .replaceAll('{kind}', kind);

    // ignore: prefer_final_locals
    Object? postBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>[];


    return apiClient.invokeAPI(
      path,
      'PUT',
      queryParams,
      postBody,
      headerParams,
      formParams,
      contentTypes.isEmpty ? null : contentTypes.first,
    );
  }

  /// Save Template
  ///
  /// Parameters:
  ///
  /// * [String] projectRef (required):
  ///
  /// * [String] kind (required):
  Future<Object?> saveTemplateApiProjectsProjectRefMailerTemplatesKindPut(String projectRef, String kind,) async {
    final response = await saveTemplateApiProjectsProjectRefMailerTemplatesKindPutWithHttpInfo(projectRef, kind,);
    if (response.statusCode >= HttpStatus.badRequest) {
      throw ApiException(response.statusCode, await _decodeBodyBytes(response));
    }
    // When a remote server returns no body with a status of 204, we shall not decode it.
    // At the time of writing this, `dart:convert` will throw an "Unexpected end of input"
    // FormatException when trying to decode an empty string.
    if (response.body.isNotEmpty && response.statusCode != HttpStatus.noContent) {
      return await apiClient.deserializeAsync(await _decodeBodyBytes(response), 'Object',) as Object;

    }
    return null;
  }
}
