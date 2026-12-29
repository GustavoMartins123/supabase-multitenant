//
// AUTO-GENERATED FILE, DO NOT MODIFY!
//
// @dart=2.18

// ignore_for_file: unused_element, unused_import
// ignore_for_file: always_put_required_named_parameters_first
// ignore_for_file: constant_identifier_names
// ignore_for_file: lines_longer_than_80_chars

part of openapi.api;


class StudioEdgeFunctionsApi {
  StudioEdgeFunctionsApi([ApiClient? apiClient]) : apiClient = apiClient ?? defaultApiClient;

  final ApiClient apiClient;

  /// Alert Acknowledge
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [int] eventId (required):
  Future<Response> alertAcknowledgeApiProjectsRefEdgeFunctionsAlertsEventIdAckPostWithHttpInfo(String ref, int eventId,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/alerts/{event_id}/ack'
      .replaceAll('{ref}', ref)
      .replaceAll('{event_id}', eventId.toString());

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

  /// Alert Acknowledge
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [int] eventId (required):
  Future<Object?> alertAcknowledgeApiProjectsRefEdgeFunctionsAlertsEventIdAckPost(String ref, int eventId,) async {
    final response = await alertAcknowledgeApiProjectsRefEdgeFunctionsAlertsEventIdAckPostWithHttpInfo(ref, eventId,);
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

  /// Alerts List
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Response> alertsListApiProjectsRefEdgeFunctionsAlertsGetWithHttpInfo(String ref,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/alerts'
      .replaceAll('{ref}', ref);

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

  /// Alerts List
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Object?> alertsListApiProjectsRefEdgeFunctionsAlertsGet(String ref,) async {
    final response = await alertsListApiProjectsRefEdgeFunctionsAlertsGetWithHttpInfo(ref,);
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

  /// Function Bundle
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [BundleBody] bundleBody (required):
  Future<Response> functionBundleApiProjectsRefEdgeFunctionsSlugBundlePostWithHttpInfo(String ref, String slug, BundleBody bundleBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/bundle'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

    // ignore: prefer_final_locals
    Object? postBody = bundleBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Bundle
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [BundleBody] bundleBody (required):
  Future<Object?> functionBundleApiProjectsRefEdgeFunctionsSlugBundlePost(String ref, String slug, BundleBody bundleBody,) async {
    final response = await functionBundleApiProjectsRefEdgeFunctionsSlugBundlePostWithHttpInfo(ref, slug, bundleBody,);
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

  /// Function Configure
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [FunctionConfigBody] functionConfigBody (required):
  Future<Response> functionConfigureApiProjectsRefEdgeFunctionsSlugConfigPutWithHttpInfo(String ref, String slug, FunctionConfigBody functionConfigBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/config'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

    // ignore: prefer_final_locals
    Object? postBody = functionConfigBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Configure
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [FunctionConfigBody] functionConfigBody (required):
  Future<Object?> functionConfigureApiProjectsRefEdgeFunctionsSlugConfigPut(String ref, String slug, FunctionConfigBody functionConfigBody,) async {
    final response = await functionConfigureApiProjectsRefEdgeFunctionsSlugConfigPutWithHttpInfo(ref, slug, functionConfigBody,);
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

  /// Function Delete
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [PublishBody] publishBody (required):
  Future<Response> functionDeleteApiProjectsRefEdgeFunctionsSlugDeleteWithHttpInfo(String ref, String slug, PublishBody publishBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

    // ignore: prefer_final_locals
    Object? postBody = publishBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Delete
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [PublishBody] publishBody (required):
  Future<Object?> functionDeleteApiProjectsRefEdgeFunctionsSlugDelete(String ref, String slug, PublishBody publishBody,) async {
    final response = await functionDeleteApiProjectsRefEdgeFunctionsSlugDeleteWithHttpInfo(ref, slug, publishBody,);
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

  /// Function Download
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Response> functionDownloadApiProjectsRefEdgeFunctionsSlugDownloadGetWithHttpInfo(String ref, String slug,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/download'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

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

  /// Function Download
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Object?> functionDownloadApiProjectsRefEdgeFunctionsSlugDownloadGet(String ref, String slug,) async {
    final response = await functionDownloadApiProjectsRefEdgeFunctionsSlugDownloadGetWithHttpInfo(ref, slug,);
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

  /// Function Get
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Response> functionGetApiProjectsRefEdgeFunctionsSlugGetWithHttpInfo(String ref, String slug,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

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

  /// Function Get
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Object?> functionGetApiProjectsRefEdgeFunctionsSlugGet(String ref, String slug,) async {
    final response = await functionGetApiProjectsRefEdgeFunctionsSlugGetWithHttpInfo(ref, slug,);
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

  /// Function Invoke
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [InvokeBody] invokeBody (required):
  Future<Response> functionInvokeApiProjectsRefEdgeFunctionsSlugInvokePostWithHttpInfo(String ref, String slug, InvokeBody invokeBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/invoke'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

    // ignore: prefer_final_locals
    Object? postBody = invokeBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Invoke
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [InvokeBody] invokeBody (required):
  Future<Object?> functionInvokeApiProjectsRefEdgeFunctionsSlugInvokePost(String ref, String slug, InvokeBody invokeBody,) async {
    final response = await functionInvokeApiProjectsRefEdgeFunctionsSlugInvokePostWithHttpInfo(ref, slug, invokeBody,);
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

  /// Function List
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Response> functionListApiProjectsRefEdgeFunctionsGetWithHttpInfo(String ref,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions'
      .replaceAll('{ref}', ref);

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

  /// Function List
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Object?> functionListApiProjectsRefEdgeFunctionsGet(String ref,) async {
    final response = await functionListApiProjectsRefEdgeFunctionsGetWithHttpInfo(ref,);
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

  /// Function Logs
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Response> functionLogsApiProjectsRefEdgeFunctionsSlugLogsGetWithHttpInfo(String ref, String slug,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/logs'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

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

  /// Function Logs
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Object?> functionLogsApiProjectsRefEdgeFunctionsSlugLogsGet(String ref, String slug,) async {
    final response = await functionLogsApiProjectsRefEdgeFunctionsSlugLogsGetWithHttpInfo(ref, slug,);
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

  /// Function Publish
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [PublishBody] publishBody (required):
  Future<Response> functionPublishApiProjectsRefEdgeFunctionsSlugPublishPostWithHttpInfo(String ref, String slug, PublishBody publishBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/publish'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

    // ignore: prefer_final_locals
    Object? postBody = publishBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Publish
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [PublishBody] publishBody (required):
  Future<Object?> functionPublishApiProjectsRefEdgeFunctionsSlugPublishPost(String ref, String slug, PublishBody publishBody,) async {
    final response = await functionPublishApiProjectsRefEdgeFunctionsSlugPublishPostWithHttpInfo(ref, slug, publishBody,);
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

  /// Function Rollback
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [RollbackBody] rollbackBody (required):
  Future<Response> functionRollbackApiProjectsRefEdgeFunctionsSlugRollbackPostWithHttpInfo(String ref, String slug, RollbackBody rollbackBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/rollback'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

    // ignore: prefer_final_locals
    Object? postBody = rollbackBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Rollback
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [RollbackBody] rollbackBody (required):
  Future<Object?> functionRollbackApiProjectsRefEdgeFunctionsSlugRollbackPost(String ref, String slug, RollbackBody rollbackBody,) async {
    final response = await functionRollbackApiProjectsRefEdgeFunctionsSlugRollbackPostWithHttpInfo(ref, slug, rollbackBody,);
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

  /// Function Save
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [DraftBody] draftBody (required):
  Future<Response> functionSaveApiProjectsRefEdgeFunctionsSlugPutWithHttpInfo(String ref, String slug, DraftBody draftBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

    // ignore: prefer_final_locals
    Object? postBody = draftBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Save
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [DraftBody] draftBody (required):
  Future<Object?> functionSaveApiProjectsRefEdgeFunctionsSlugPut(String ref, String slug, DraftBody draftBody,) async {
    final response = await functionSaveApiProjectsRefEdgeFunctionsSlugPutWithHttpInfo(ref, slug, draftBody,);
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

  /// Function Schedule Create
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [ScheduleCreateBody] scheduleCreateBody (required):
  Future<Response> functionScheduleCreateApiProjectsRefEdgeFunctionsSlugSchedulesPostWithHttpInfo(String ref, String slug, ScheduleCreateBody scheduleCreateBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/schedules'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

    // ignore: prefer_final_locals
    Object? postBody = scheduleCreateBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Schedule Create
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [ScheduleCreateBody] scheduleCreateBody (required):
  Future<Object?> functionScheduleCreateApiProjectsRefEdgeFunctionsSlugSchedulesPost(String ref, String slug, ScheduleCreateBody scheduleCreateBody,) async {
    final response = await functionScheduleCreateApiProjectsRefEdgeFunctionsSlugSchedulesPostWithHttpInfo(ref, slug, scheduleCreateBody,);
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

  /// Function Schedule Delete
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [String] scheduleId (required):
  Future<Response> functionScheduleDeleteApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdDeleteWithHttpInfo(String ref, String slug, String scheduleId,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/schedules/{schedule_id}'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug)
      .replaceAll('{schedule_id}', scheduleId);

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

  /// Function Schedule Delete
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [String] scheduleId (required):
  Future<Object?> functionScheduleDeleteApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdDelete(String ref, String slug, String scheduleId,) async {
    final response = await functionScheduleDeleteApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdDeleteWithHttpInfo(ref, slug, scheduleId,);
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

  /// Function Schedule Trigger
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [String] scheduleId (required):
  Future<Response> functionScheduleTriggerApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdTriggerPostWithHttpInfo(String ref, String slug, String scheduleId,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/schedules/{schedule_id}/trigger'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug)
      .replaceAll('{schedule_id}', scheduleId);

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

  /// Function Schedule Trigger
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [String] scheduleId (required):
  Future<Object?> functionScheduleTriggerApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdTriggerPost(String ref, String slug, String scheduleId,) async {
    final response = await functionScheduleTriggerApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdTriggerPostWithHttpInfo(ref, slug, scheduleId,);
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

  /// Function Schedule Update
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [String] scheduleId (required):
  ///
  /// * [ScheduleUpdateBody] scheduleUpdateBody (required):
  Future<Response> functionScheduleUpdateApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdPutWithHttpInfo(String ref, String slug, String scheduleId, ScheduleUpdateBody scheduleUpdateBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/schedules/{schedule_id}'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug)
      .replaceAll('{schedule_id}', scheduleId);

    // ignore: prefer_final_locals
    Object? postBody = scheduleUpdateBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Schedule Update
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [String] scheduleId (required):
  ///
  /// * [ScheduleUpdateBody] scheduleUpdateBody (required):
  Future<Object?> functionScheduleUpdateApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdPut(String ref, String slug, String scheduleId, ScheduleUpdateBody scheduleUpdateBody,) async {
    final response = await functionScheduleUpdateApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdPutWithHttpInfo(ref, slug, scheduleId, scheduleUpdateBody,);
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

  /// Function Schedules List
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Response> functionSchedulesListApiProjectsRefEdgeFunctionsSlugSchedulesGetWithHttpInfo(String ref, String slug,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/schedules'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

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

  /// Function Schedules List
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Object?> functionSchedulesListApiProjectsRefEdgeFunctionsSlugSchedulesGet(String ref, String slug,) async {
    final response = await functionSchedulesListApiProjectsRefEdgeFunctionsSlugSchedulesGetWithHttpInfo(ref, slug,);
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

  /// Function Unpublish
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [PublishBody] publishBody (required):
  Future<Response> functionUnpublishApiProjectsRefEdgeFunctionsSlugUnpublishPostWithHttpInfo(String ref, String slug, PublishBody publishBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/unpublish'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

    // ignore: prefer_final_locals
    Object? postBody = publishBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Function Unpublish
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [PublishBody] publishBody (required):
  Future<Object?> functionUnpublishApiProjectsRefEdgeFunctionsSlugUnpublishPost(String ref, String slug, PublishBody publishBody,) async {
    final response = await functionUnpublishApiProjectsRefEdgeFunctionsSlugUnpublishPostWithHttpInfo(ref, slug, publishBody,);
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

  /// Function Version Detail
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [String] revision (required):
  Future<Response> functionVersionDetailApiProjectsRefEdgeFunctionsSlugVersionsRevisionGetWithHttpInfo(String ref, String slug, String revision,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/versions/{revision}'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug)
      .replaceAll('{revision}', revision);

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

  /// Function Version Detail
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  ///
  /// * [String] revision (required):
  Future<Object?> functionVersionDetailApiProjectsRefEdgeFunctionsSlugVersionsRevisionGet(String ref, String slug, String revision,) async {
    final response = await functionVersionDetailApiProjectsRefEdgeFunctionsSlugVersionsRevisionGetWithHttpInfo(ref, slug, revision,);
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

  /// Function Version Diff
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Response> functionVersionDiffApiProjectsRefEdgeFunctionsSlugDiffGetWithHttpInfo(String ref, String slug,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/diff'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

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

  /// Function Version Diff
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Object?> functionVersionDiffApiProjectsRefEdgeFunctionsSlugDiffGet(String ref, String slug,) async {
    final response = await functionVersionDiffApiProjectsRefEdgeFunctionsSlugDiffGetWithHttpInfo(ref, slug,);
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

  /// Function Versions
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Response> functionVersionsApiProjectsRefEdgeFunctionsSlugVersionsGetWithHttpInfo(String ref, String slug,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/{slug}/versions'
      .replaceAll('{ref}', ref)
      .replaceAll('{slug}', slug);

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

  /// Function Versions
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] slug (required):
  Future<Object?> functionVersionsApiProjectsRefEdgeFunctionsSlugVersionsGet(String ref, String slug,) async {
    final response = await functionVersionsApiProjectsRefEdgeFunctionsSlugVersionsGetWithHttpInfo(ref, slug,);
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

  /// Logs List
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Response> logsListApiProjectsRefEdgeFunctionsLogsGetWithHttpInfo(String ref,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/logs'
      .replaceAll('{ref}', ref);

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

  /// Logs List
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Object?> logsListApiProjectsRefEdgeFunctionsLogsGet(String ref,) async {
    final response = await logsListApiProjectsRefEdgeFunctionsLogsGetWithHttpInfo(ref,);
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

  /// Quotas Get
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Response> quotasGetApiProjectsRefEdgeFunctionsQuotasGetWithHttpInfo(String ref,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/quotas'
      .replaceAll('{ref}', ref);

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

  /// Quotas Get
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Object?> quotasGetApiProjectsRefEdgeFunctionsQuotasGet(String ref,) async {
    final response = await quotasGetApiProjectsRefEdgeFunctionsQuotasGetWithHttpInfo(ref,);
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

  /// Quotas Update
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [QuotasUpdateBody] quotasUpdateBody (required):
  Future<Response> quotasUpdateApiProjectsRefEdgeFunctionsQuotasPutWithHttpInfo(String ref, QuotasUpdateBody quotasUpdateBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/quotas'
      .replaceAll('{ref}', ref);

    // ignore: prefer_final_locals
    Object? postBody = quotasUpdateBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Quotas Update
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [QuotasUpdateBody] quotasUpdateBody (required):
  Future<Object?> quotasUpdateApiProjectsRefEdgeFunctionsQuotasPut(String ref, QuotasUpdateBody quotasUpdateBody,) async {
    final response = await quotasUpdateApiProjectsRefEdgeFunctionsQuotasPutWithHttpInfo(ref, quotasUpdateBody,);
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

  /// Registries List
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Response> registriesListApiProjectsRefEdgeFunctionsRegistriesGetWithHttpInfo(String ref,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/registries'
      .replaceAll('{ref}', ref);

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

  /// Registries List
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Object?> registriesListApiProjectsRefEdgeFunctionsRegistriesGet(String ref,) async {
    final response = await registriesListApiProjectsRefEdgeFunctionsRegistriesGetWithHttpInfo(ref,);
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

  /// Registry Create
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [RegistryCreateBody] registryCreateBody (required):
  Future<Response> registryCreateApiProjectsRefEdgeFunctionsRegistriesPostWithHttpInfo(String ref, RegistryCreateBody registryCreateBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/registries'
      .replaceAll('{ref}', ref);

    // ignore: prefer_final_locals
    Object? postBody = registryCreateBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Registry Create
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [RegistryCreateBody] registryCreateBody (required):
  Future<Object?> registryCreateApiProjectsRefEdgeFunctionsRegistriesPost(String ref, RegistryCreateBody registryCreateBody,) async {
    final response = await registryCreateApiProjectsRefEdgeFunctionsRegistriesPostWithHttpInfo(ref, registryCreateBody,);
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

  /// Registry Delete
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] registryId (required):
  Future<Response> registryDeleteApiProjectsRefEdgeFunctionsRegistriesRegistryIdDeleteWithHttpInfo(String ref, String registryId,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/registries/{registry_id}'
      .replaceAll('{ref}', ref)
      .replaceAll('{registry_id}', registryId);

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

  /// Registry Delete
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] registryId (required):
  Future<Object?> registryDeleteApiProjectsRefEdgeFunctionsRegistriesRegistryIdDelete(String ref, String registryId,) async {
    final response = await registryDeleteApiProjectsRefEdgeFunctionsRegistriesRegistryIdDeleteWithHttpInfo(ref, registryId,);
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

  /// Registry Update
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] registryId (required):
  ///
  /// * [RegistryUpdateBody] registryUpdateBody (required):
  Future<Response> registryUpdateApiProjectsRefEdgeFunctionsRegistriesRegistryIdPutWithHttpInfo(String ref, String registryId, RegistryUpdateBody registryUpdateBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/registries/{registry_id}'
      .replaceAll('{ref}', ref)
      .replaceAll('{registry_id}', registryId);

    // ignore: prefer_final_locals
    Object? postBody = registryUpdateBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Registry Update
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] registryId (required):
  ///
  /// * [RegistryUpdateBody] registryUpdateBody (required):
  Future<Object?> registryUpdateApiProjectsRefEdgeFunctionsRegistriesRegistryIdPut(String ref, String registryId, RegistryUpdateBody registryUpdateBody,) async {
    final response = await registryUpdateApiProjectsRefEdgeFunctionsRegistriesRegistryIdPutWithHttpInfo(ref, registryId, registryUpdateBody,);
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

  /// Schedules List Project
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Response> schedulesListProjectApiProjectsRefEdgeFunctionsSchedulesGetWithHttpInfo(String ref,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/schedules'
      .replaceAll('{ref}', ref);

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

  /// Schedules List Project
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Object?> schedulesListProjectApiProjectsRefEdgeFunctionsSchedulesGet(String ref,) async {
    final response = await schedulesListProjectApiProjectsRefEdgeFunctionsSchedulesGetWithHttpInfo(ref,);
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

  /// Secret Delete
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] secretName (required):
  Future<Response> secretDeleteApiProjectsRefEdgeFunctionsSecretsSecretNameDeleteWithHttpInfo(String ref, String secretName,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/secrets/{secret_name}'
      .replaceAll('{ref}', ref)
      .replaceAll('{secret_name}', secretName);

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

  /// Secret Delete
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [String] secretName (required):
  Future<Object?> secretDeleteApiProjectsRefEdgeFunctionsSecretsSecretNameDelete(String ref, String secretName,) async {
    final response = await secretDeleteApiProjectsRefEdgeFunctionsSecretsSecretNameDeleteWithHttpInfo(ref, secretName,);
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

  /// Secrets List
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Response> secretsListApiProjectsRefEdgeFunctionsSecretsGetWithHttpInfo(String ref,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/secrets'
      .replaceAll('{ref}', ref);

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

  /// Secrets List
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Object?> secretsListApiProjectsRefEdgeFunctionsSecretsGet(String ref,) async {
    final response = await secretsListApiProjectsRefEdgeFunctionsSecretsGetWithHttpInfo(ref,);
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

  /// Secrets Upsert
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [SecretsUpdateBody] secretsUpdateBody (required):
  Future<Response> secretsUpsertApiProjectsRefEdgeFunctionsSecretsPutWithHttpInfo(String ref, SecretsUpdateBody secretsUpdateBody,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/secrets'
      .replaceAll('{ref}', ref);

    // ignore: prefer_final_locals
    Object? postBody = secretsUpdateBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Secrets Upsert
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [SecretsUpdateBody] secretsUpdateBody (required):
  Future<Object?> secretsUpsertApiProjectsRefEdgeFunctionsSecretsPut(String ref, SecretsUpdateBody secretsUpdateBody,) async {
    final response = await secretsUpsertApiProjectsRefEdgeFunctionsSecretsPutWithHttpInfo(ref, secretsUpdateBody,);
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

  /// Templates List
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Response> templatesListApiProjectsRefEdgeFunctionsTemplatesGetWithHttpInfo(String ref,) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/templates'
      .replaceAll('{ref}', ref);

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

  /// Templates List
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  Future<Object?> templatesListApiProjectsRefEdgeFunctionsTemplatesGet(String ref,) async {
    final response = await templatesListApiProjectsRefEdgeFunctionsTemplatesGetWithHttpInfo(ref,);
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

  /// Versions Gc
  ///
  /// Note: This method returns the HTTP [Response].
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [GcBody] gcBody:
  Future<Response> versionsGcApiProjectsRefEdgeFunctionsGcPostWithHttpInfo(String ref, { GcBody? gcBody, }) async {
    // ignore: prefer_const_declarations
    final path = r'/api/projects/{ref}/edge-functions/gc'
      .replaceAll('{ref}', ref);

    // ignore: prefer_final_locals
    Object? postBody = gcBody;

    final queryParams = <QueryParam>[];
    final headerParams = <String, String>{};
    final formParams = <String, String>{};

    const contentTypes = <String>['application/json'];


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

  /// Versions Gc
  ///
  /// Parameters:
  ///
  /// * [String] ref (required):
  ///
  /// * [GcBody] gcBody:
  Future<Object?> versionsGcApiProjectsRefEdgeFunctionsGcPost(String ref, { GcBody? gcBody, }) async {
    final response = await versionsGcApiProjectsRefEdgeFunctionsGcPostWithHttpInfo(ref,  gcBody: gcBody, );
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
