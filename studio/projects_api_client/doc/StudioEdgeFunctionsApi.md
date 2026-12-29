# projects_api_client.api.StudioEdgeFunctionsApi

## Load the API package
```dart
import 'package:projects_api_client/api.dart';
```

All URIs are relative to *http://localhost*

Method | HTTP request | Description
------------- | ------------- | -------------
[**alertAcknowledgeApiProjectsRefEdgeFunctionsAlertsEventIdAckPost**](StudioEdgeFunctionsApi.md#alertacknowledgeapiprojectsrefedgefunctionsalertseventidackpost) | **POST** /api/projects/{ref}/edge-functions/alerts/{event_id}/ack | Alert Acknowledge
[**alertsListApiProjectsRefEdgeFunctionsAlertsGet**](StudioEdgeFunctionsApi.md#alertslistapiprojectsrefedgefunctionsalertsget) | **GET** /api/projects/{ref}/edge-functions/alerts | Alerts List
[**functionBundleApiProjectsRefEdgeFunctionsSlugBundlePost**](StudioEdgeFunctionsApi.md#functionbundleapiprojectsrefedgefunctionsslugbundlepost) | **POST** /api/projects/{ref}/edge-functions/{slug}/bundle | Function Bundle
[**functionConfigureApiProjectsRefEdgeFunctionsSlugConfigPut**](StudioEdgeFunctionsApi.md#functionconfigureapiprojectsrefedgefunctionsslugconfigput) | **PUT** /api/projects/{ref}/edge-functions/{slug}/config | Function Configure
[**functionDeleteApiProjectsRefEdgeFunctionsSlugDelete**](StudioEdgeFunctionsApi.md#functiondeleteapiprojectsrefedgefunctionsslugdelete) | **DELETE** /api/projects/{ref}/edge-functions/{slug} | Function Delete
[**functionDownloadApiProjectsRefEdgeFunctionsSlugDownloadGet**](StudioEdgeFunctionsApi.md#functiondownloadapiprojectsrefedgefunctionsslugdownloadget) | **GET** /api/projects/{ref}/edge-functions/{slug}/download | Function Download
[**functionGetApiProjectsRefEdgeFunctionsSlugGet**](StudioEdgeFunctionsApi.md#functiongetapiprojectsrefedgefunctionsslugget) | **GET** /api/projects/{ref}/edge-functions/{slug} | Function Get
[**functionInvokeApiProjectsRefEdgeFunctionsSlugInvokePost**](StudioEdgeFunctionsApi.md#functioninvokeapiprojectsrefedgefunctionssluginvokepost) | **POST** /api/projects/{ref}/edge-functions/{slug}/invoke | Function Invoke
[**functionListApiProjectsRefEdgeFunctionsGet**](StudioEdgeFunctionsApi.md#functionlistapiprojectsrefedgefunctionsget) | **GET** /api/projects/{ref}/edge-functions | Function List
[**functionLogsApiProjectsRefEdgeFunctionsSlugLogsGet**](StudioEdgeFunctionsApi.md#functionlogsapiprojectsrefedgefunctionssluglogsget) | **GET** /api/projects/{ref}/edge-functions/{slug}/logs | Function Logs
[**functionPublishApiProjectsRefEdgeFunctionsSlugPublishPost**](StudioEdgeFunctionsApi.md#functionpublishapiprojectsrefedgefunctionsslugpublishpost) | **POST** /api/projects/{ref}/edge-functions/{slug}/publish | Function Publish
[**functionRollbackApiProjectsRefEdgeFunctionsSlugRollbackPost**](StudioEdgeFunctionsApi.md#functionrollbackapiprojectsrefedgefunctionsslugrollbackpost) | **POST** /api/projects/{ref}/edge-functions/{slug}/rollback | Function Rollback
[**functionSaveApiProjectsRefEdgeFunctionsSlugPut**](StudioEdgeFunctionsApi.md#functionsaveapiprojectsrefedgefunctionsslugput) | **PUT** /api/projects/{ref}/edge-functions/{slug} | Function Save
[**functionScheduleCreateApiProjectsRefEdgeFunctionsSlugSchedulesPost**](StudioEdgeFunctionsApi.md#functionschedulecreateapiprojectsrefedgefunctionsslugschedulespost) | **POST** /api/projects/{ref}/edge-functions/{slug}/schedules | Function Schedule Create
[**functionScheduleDeleteApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdDelete**](StudioEdgeFunctionsApi.md#functionscheduledeleteapiprojectsrefedgefunctionsslugschedulesscheduleiddelete) | **DELETE** /api/projects/{ref}/edge-functions/{slug}/schedules/{schedule_id} | Function Schedule Delete
[**functionScheduleTriggerApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdTriggerPost**](StudioEdgeFunctionsApi.md#functionscheduletriggerapiprojectsrefedgefunctionsslugschedulesscheduleidtriggerpost) | **POST** /api/projects/{ref}/edge-functions/{slug}/schedules/{schedule_id}/trigger | Function Schedule Trigger
[**functionScheduleUpdateApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdPut**](StudioEdgeFunctionsApi.md#functionscheduleupdateapiprojectsrefedgefunctionsslugschedulesscheduleidput) | **PUT** /api/projects/{ref}/edge-functions/{slug}/schedules/{schedule_id} | Function Schedule Update
[**functionSchedulesListApiProjectsRefEdgeFunctionsSlugSchedulesGet**](StudioEdgeFunctionsApi.md#functionscheduleslistapiprojectsrefedgefunctionsslugschedulesget) | **GET** /api/projects/{ref}/edge-functions/{slug}/schedules | Function Schedules List
[**functionUnpublishApiProjectsRefEdgeFunctionsSlugUnpublishPost**](StudioEdgeFunctionsApi.md#functionunpublishapiprojectsrefedgefunctionsslugunpublishpost) | **POST** /api/projects/{ref}/edge-functions/{slug}/unpublish | Function Unpublish
[**functionVersionDetailApiProjectsRefEdgeFunctionsSlugVersionsRevisionGet**](StudioEdgeFunctionsApi.md#functionversiondetailapiprojectsrefedgefunctionsslugversionsrevisionget) | **GET** /api/projects/{ref}/edge-functions/{slug}/versions/{revision} | Function Version Detail
[**functionVersionDiffApiProjectsRefEdgeFunctionsSlugDiffGet**](StudioEdgeFunctionsApi.md#functionversiondiffapiprojectsrefedgefunctionsslugdiffget) | **GET** /api/projects/{ref}/edge-functions/{slug}/diff | Function Version Diff
[**functionVersionsApiProjectsRefEdgeFunctionsSlugVersionsGet**](StudioEdgeFunctionsApi.md#functionversionsapiprojectsrefedgefunctionsslugversionsget) | **GET** /api/projects/{ref}/edge-functions/{slug}/versions | Function Versions
[**logsListApiProjectsRefEdgeFunctionsLogsGet**](StudioEdgeFunctionsApi.md#logslistapiprojectsrefedgefunctionslogsget) | **GET** /api/projects/{ref}/edge-functions/logs | Logs List
[**quotasGetApiProjectsRefEdgeFunctionsQuotasGet**](StudioEdgeFunctionsApi.md#quotasgetapiprojectsrefedgefunctionsquotasget) | **GET** /api/projects/{ref}/edge-functions/quotas | Quotas Get
[**quotasUpdateApiProjectsRefEdgeFunctionsQuotasPut**](StudioEdgeFunctionsApi.md#quotasupdateapiprojectsrefedgefunctionsquotasput) | **PUT** /api/projects/{ref}/edge-functions/quotas | Quotas Update
[**registriesListApiProjectsRefEdgeFunctionsRegistriesGet**](StudioEdgeFunctionsApi.md#registrieslistapiprojectsrefedgefunctionsregistriesget) | **GET** /api/projects/{ref}/edge-functions/registries | Registries List
[**registryCreateApiProjectsRefEdgeFunctionsRegistriesPost**](StudioEdgeFunctionsApi.md#registrycreateapiprojectsrefedgefunctionsregistriespost) | **POST** /api/projects/{ref}/edge-functions/registries | Registry Create
[**registryDeleteApiProjectsRefEdgeFunctionsRegistriesRegistryIdDelete**](StudioEdgeFunctionsApi.md#registrydeleteapiprojectsrefedgefunctionsregistriesregistryiddelete) | **DELETE** /api/projects/{ref}/edge-functions/registries/{registry_id} | Registry Delete
[**registryUpdateApiProjectsRefEdgeFunctionsRegistriesRegistryIdPut**](StudioEdgeFunctionsApi.md#registryupdateapiprojectsrefedgefunctionsregistriesregistryidput) | **PUT** /api/projects/{ref}/edge-functions/registries/{registry_id} | Registry Update
[**schedulesListProjectApiProjectsRefEdgeFunctionsSchedulesGet**](StudioEdgeFunctionsApi.md#scheduleslistprojectapiprojectsrefedgefunctionsschedulesget) | **GET** /api/projects/{ref}/edge-functions/schedules | Schedules List Project
[**secretDeleteApiProjectsRefEdgeFunctionsSecretsSecretNameDelete**](StudioEdgeFunctionsApi.md#secretdeleteapiprojectsrefedgefunctionssecretssecretnamedelete) | **DELETE** /api/projects/{ref}/edge-functions/secrets/{secret_name} | Secret Delete
[**secretsListApiProjectsRefEdgeFunctionsSecretsGet**](StudioEdgeFunctionsApi.md#secretslistapiprojectsrefedgefunctionssecretsget) | **GET** /api/projects/{ref}/edge-functions/secrets | Secrets List
[**secretsUpsertApiProjectsRefEdgeFunctionsSecretsPut**](StudioEdgeFunctionsApi.md#secretsupsertapiprojectsrefedgefunctionssecretsput) | **PUT** /api/projects/{ref}/edge-functions/secrets | Secrets Upsert
[**templatesListApiProjectsRefEdgeFunctionsTemplatesGet**](StudioEdgeFunctionsApi.md#templateslistapiprojectsrefedgefunctionstemplatesget) | **GET** /api/projects/{ref}/edge-functions/templates | Templates List
[**versionsGcApiProjectsRefEdgeFunctionsGcPost**](StudioEdgeFunctionsApi.md#versionsgcapiprojectsrefedgefunctionsgcpost) | **POST** /api/projects/{ref}/edge-functions/gc | Versions Gc


# **alertAcknowledgeApiProjectsRefEdgeFunctionsAlertsEventIdAckPost**
> Object alertAcknowledgeApiProjectsRefEdgeFunctionsAlertsEventIdAckPost(ref, eventId)

Alert Acknowledge

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final eventId = 56; // int |

try {
    final result = api_instance.alertAcknowledgeApiProjectsRefEdgeFunctionsAlertsEventIdAckPost(ref, eventId);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->alertAcknowledgeApiProjectsRefEdgeFunctionsAlertsEventIdAckPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **eventId** | **int**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **alertsListApiProjectsRefEdgeFunctionsAlertsGet**
> Object alertsListApiProjectsRefEdgeFunctionsAlertsGet(ref)

Alerts List

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |

try {
    final result = api_instance.alertsListApiProjectsRefEdgeFunctionsAlertsGet(ref);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->alertsListApiProjectsRefEdgeFunctionsAlertsGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionBundleApiProjectsRefEdgeFunctionsSlugBundlePost**
> Object functionBundleApiProjectsRefEdgeFunctionsSlugBundlePost(ref, slug, bundleBody)

Function Bundle

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final bundleBody = BundleBody(); // BundleBody |

try {
    final result = api_instance.functionBundleApiProjectsRefEdgeFunctionsSlugBundlePost(ref, slug, bundleBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionBundleApiProjectsRefEdgeFunctionsSlugBundlePost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **bundleBody** | [**BundleBody**](BundleBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionConfigureApiProjectsRefEdgeFunctionsSlugConfigPut**
> Object functionConfigureApiProjectsRefEdgeFunctionsSlugConfigPut(ref, slug, functionConfigBody)

Function Configure

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final functionConfigBody = FunctionConfigBody(); // FunctionConfigBody |

try {
    final result = api_instance.functionConfigureApiProjectsRefEdgeFunctionsSlugConfigPut(ref, slug, functionConfigBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionConfigureApiProjectsRefEdgeFunctionsSlugConfigPut: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **functionConfigBody** | [**FunctionConfigBody**](FunctionConfigBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionDeleteApiProjectsRefEdgeFunctionsSlugDelete**
> Object functionDeleteApiProjectsRefEdgeFunctionsSlugDelete(ref, slug, publishBody)

Function Delete

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final publishBody = PublishBody(); // PublishBody |

try {
    final result = api_instance.functionDeleteApiProjectsRefEdgeFunctionsSlugDelete(ref, slug, publishBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionDeleteApiProjectsRefEdgeFunctionsSlugDelete: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **publishBody** | [**PublishBody**](PublishBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionDownloadApiProjectsRefEdgeFunctionsSlugDownloadGet**
> Object functionDownloadApiProjectsRefEdgeFunctionsSlugDownloadGet(ref, slug)

Function Download

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |

try {
    final result = api_instance.functionDownloadApiProjectsRefEdgeFunctionsSlugDownloadGet(ref, slug);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionDownloadApiProjectsRefEdgeFunctionsSlugDownloadGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionGetApiProjectsRefEdgeFunctionsSlugGet**
> Object functionGetApiProjectsRefEdgeFunctionsSlugGet(ref, slug)

Function Get

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |

try {
    final result = api_instance.functionGetApiProjectsRefEdgeFunctionsSlugGet(ref, slug);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionGetApiProjectsRefEdgeFunctionsSlugGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionInvokeApiProjectsRefEdgeFunctionsSlugInvokePost**
> Object functionInvokeApiProjectsRefEdgeFunctionsSlugInvokePost(ref, slug, invokeBody)

Function Invoke

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final invokeBody = InvokeBody(); // InvokeBody |

try {
    final result = api_instance.functionInvokeApiProjectsRefEdgeFunctionsSlugInvokePost(ref, slug, invokeBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionInvokeApiProjectsRefEdgeFunctionsSlugInvokePost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **invokeBody** | [**InvokeBody**](InvokeBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionListApiProjectsRefEdgeFunctionsGet**
> Object functionListApiProjectsRefEdgeFunctionsGet(ref)

Function List

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |

try {
    final result = api_instance.functionListApiProjectsRefEdgeFunctionsGet(ref);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionListApiProjectsRefEdgeFunctionsGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionLogsApiProjectsRefEdgeFunctionsSlugLogsGet**
> Object functionLogsApiProjectsRefEdgeFunctionsSlugLogsGet(ref, slug)

Function Logs

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |

try {
    final result = api_instance.functionLogsApiProjectsRefEdgeFunctionsSlugLogsGet(ref, slug);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionLogsApiProjectsRefEdgeFunctionsSlugLogsGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionPublishApiProjectsRefEdgeFunctionsSlugPublishPost**
> Object functionPublishApiProjectsRefEdgeFunctionsSlugPublishPost(ref, slug, publishBody)

Function Publish

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final publishBody = PublishBody(); // PublishBody |

try {
    final result = api_instance.functionPublishApiProjectsRefEdgeFunctionsSlugPublishPost(ref, slug, publishBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionPublishApiProjectsRefEdgeFunctionsSlugPublishPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **publishBody** | [**PublishBody**](PublishBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionRollbackApiProjectsRefEdgeFunctionsSlugRollbackPost**
> Object functionRollbackApiProjectsRefEdgeFunctionsSlugRollbackPost(ref, slug, rollbackBody)

Function Rollback

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final rollbackBody = RollbackBody(); // RollbackBody |

try {
    final result = api_instance.functionRollbackApiProjectsRefEdgeFunctionsSlugRollbackPost(ref, slug, rollbackBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionRollbackApiProjectsRefEdgeFunctionsSlugRollbackPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **rollbackBody** | [**RollbackBody**](RollbackBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionSaveApiProjectsRefEdgeFunctionsSlugPut**
> Object functionSaveApiProjectsRefEdgeFunctionsSlugPut(ref, slug, draftBody)

Function Save

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final draftBody = DraftBody(); // DraftBody |

try {
    final result = api_instance.functionSaveApiProjectsRefEdgeFunctionsSlugPut(ref, slug, draftBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionSaveApiProjectsRefEdgeFunctionsSlugPut: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **draftBody** | [**DraftBody**](DraftBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionScheduleCreateApiProjectsRefEdgeFunctionsSlugSchedulesPost**
> Object functionScheduleCreateApiProjectsRefEdgeFunctionsSlugSchedulesPost(ref, slug, scheduleCreateBody)

Function Schedule Create

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final scheduleCreateBody = ScheduleCreateBody(); // ScheduleCreateBody |

try {
    final result = api_instance.functionScheduleCreateApiProjectsRefEdgeFunctionsSlugSchedulesPost(ref, slug, scheduleCreateBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionScheduleCreateApiProjectsRefEdgeFunctionsSlugSchedulesPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **scheduleCreateBody** | [**ScheduleCreateBody**](ScheduleCreateBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionScheduleDeleteApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdDelete**
> Object functionScheduleDeleteApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdDelete(ref, slug, scheduleId)

Function Schedule Delete

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final scheduleId = scheduleId_example; // String |

try {
    final result = api_instance.functionScheduleDeleteApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdDelete(ref, slug, scheduleId);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionScheduleDeleteApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdDelete: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **scheduleId** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionScheduleTriggerApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdTriggerPost**
> Object functionScheduleTriggerApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdTriggerPost(ref, slug, scheduleId)

Function Schedule Trigger

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final scheduleId = scheduleId_example; // String |

try {
    final result = api_instance.functionScheduleTriggerApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdTriggerPost(ref, slug, scheduleId);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionScheduleTriggerApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdTriggerPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **scheduleId** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionScheduleUpdateApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdPut**
> Object functionScheduleUpdateApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdPut(ref, slug, scheduleId, scheduleUpdateBody)

Function Schedule Update

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final scheduleId = scheduleId_example; // String |
final scheduleUpdateBody = ScheduleUpdateBody(); // ScheduleUpdateBody |

try {
    final result = api_instance.functionScheduleUpdateApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdPut(ref, slug, scheduleId, scheduleUpdateBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionScheduleUpdateApiProjectsRefEdgeFunctionsSlugSchedulesScheduleIdPut: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **scheduleId** | **String**|  |
 **scheduleUpdateBody** | [**ScheduleUpdateBody**](ScheduleUpdateBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionSchedulesListApiProjectsRefEdgeFunctionsSlugSchedulesGet**
> Object functionSchedulesListApiProjectsRefEdgeFunctionsSlugSchedulesGet(ref, slug)

Function Schedules List

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |

try {
    final result = api_instance.functionSchedulesListApiProjectsRefEdgeFunctionsSlugSchedulesGet(ref, slug);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionSchedulesListApiProjectsRefEdgeFunctionsSlugSchedulesGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionUnpublishApiProjectsRefEdgeFunctionsSlugUnpublishPost**
> Object functionUnpublishApiProjectsRefEdgeFunctionsSlugUnpublishPost(ref, slug, publishBody)

Function Unpublish

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final publishBody = PublishBody(); // PublishBody |

try {
    final result = api_instance.functionUnpublishApiProjectsRefEdgeFunctionsSlugUnpublishPost(ref, slug, publishBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionUnpublishApiProjectsRefEdgeFunctionsSlugUnpublishPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **publishBody** | [**PublishBody**](PublishBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionVersionDetailApiProjectsRefEdgeFunctionsSlugVersionsRevisionGet**
> Object functionVersionDetailApiProjectsRefEdgeFunctionsSlugVersionsRevisionGet(ref, slug, revision)

Function Version Detail

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |
final revision = revision_example; // String |

try {
    final result = api_instance.functionVersionDetailApiProjectsRefEdgeFunctionsSlugVersionsRevisionGet(ref, slug, revision);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionVersionDetailApiProjectsRefEdgeFunctionsSlugVersionsRevisionGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |
 **revision** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionVersionDiffApiProjectsRefEdgeFunctionsSlugDiffGet**
> Object functionVersionDiffApiProjectsRefEdgeFunctionsSlugDiffGet(ref, slug)

Function Version Diff

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |

try {
    final result = api_instance.functionVersionDiffApiProjectsRefEdgeFunctionsSlugDiffGet(ref, slug);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionVersionDiffApiProjectsRefEdgeFunctionsSlugDiffGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **functionVersionsApiProjectsRefEdgeFunctionsSlugVersionsGet**
> Object functionVersionsApiProjectsRefEdgeFunctionsSlugVersionsGet(ref, slug)

Function Versions

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final slug = slug_example; // String |

try {
    final result = api_instance.functionVersionsApiProjectsRefEdgeFunctionsSlugVersionsGet(ref, slug);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->functionVersionsApiProjectsRefEdgeFunctionsSlugVersionsGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **slug** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **logsListApiProjectsRefEdgeFunctionsLogsGet**
> Object logsListApiProjectsRefEdgeFunctionsLogsGet(ref)

Logs List

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |

try {
    final result = api_instance.logsListApiProjectsRefEdgeFunctionsLogsGet(ref);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->logsListApiProjectsRefEdgeFunctionsLogsGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **quotasGetApiProjectsRefEdgeFunctionsQuotasGet**
> Object quotasGetApiProjectsRefEdgeFunctionsQuotasGet(ref)

Quotas Get

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |

try {
    final result = api_instance.quotasGetApiProjectsRefEdgeFunctionsQuotasGet(ref);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->quotasGetApiProjectsRefEdgeFunctionsQuotasGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **quotasUpdateApiProjectsRefEdgeFunctionsQuotasPut**
> Object quotasUpdateApiProjectsRefEdgeFunctionsQuotasPut(ref, quotasUpdateBody)

Quotas Update

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final quotasUpdateBody = QuotasUpdateBody(); // QuotasUpdateBody |

try {
    final result = api_instance.quotasUpdateApiProjectsRefEdgeFunctionsQuotasPut(ref, quotasUpdateBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->quotasUpdateApiProjectsRefEdgeFunctionsQuotasPut: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **quotasUpdateBody** | [**QuotasUpdateBody**](QuotasUpdateBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **registriesListApiProjectsRefEdgeFunctionsRegistriesGet**
> Object registriesListApiProjectsRefEdgeFunctionsRegistriesGet(ref)

Registries List

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |

try {
    final result = api_instance.registriesListApiProjectsRefEdgeFunctionsRegistriesGet(ref);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->registriesListApiProjectsRefEdgeFunctionsRegistriesGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **registryCreateApiProjectsRefEdgeFunctionsRegistriesPost**
> Object registryCreateApiProjectsRefEdgeFunctionsRegistriesPost(ref, registryCreateBody)

Registry Create

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final registryCreateBody = RegistryCreateBody(); // RegistryCreateBody |

try {
    final result = api_instance.registryCreateApiProjectsRefEdgeFunctionsRegistriesPost(ref, registryCreateBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->registryCreateApiProjectsRefEdgeFunctionsRegistriesPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **registryCreateBody** | [**RegistryCreateBody**](RegistryCreateBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **registryDeleteApiProjectsRefEdgeFunctionsRegistriesRegistryIdDelete**
> Object registryDeleteApiProjectsRefEdgeFunctionsRegistriesRegistryIdDelete(ref, registryId)

Registry Delete

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final registryId = registryId_example; // String |

try {
    final result = api_instance.registryDeleteApiProjectsRefEdgeFunctionsRegistriesRegistryIdDelete(ref, registryId);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->registryDeleteApiProjectsRefEdgeFunctionsRegistriesRegistryIdDelete: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **registryId** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **registryUpdateApiProjectsRefEdgeFunctionsRegistriesRegistryIdPut**
> Object registryUpdateApiProjectsRefEdgeFunctionsRegistriesRegistryIdPut(ref, registryId, registryUpdateBody)

Registry Update

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final registryId = registryId_example; // String |
final registryUpdateBody = RegistryUpdateBody(); // RegistryUpdateBody |

try {
    final result = api_instance.registryUpdateApiProjectsRefEdgeFunctionsRegistriesRegistryIdPut(ref, registryId, registryUpdateBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->registryUpdateApiProjectsRefEdgeFunctionsRegistriesRegistryIdPut: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **registryId** | **String**|  |
 **registryUpdateBody** | [**RegistryUpdateBody**](RegistryUpdateBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **schedulesListProjectApiProjectsRefEdgeFunctionsSchedulesGet**
> Object schedulesListProjectApiProjectsRefEdgeFunctionsSchedulesGet(ref)

Schedules List Project

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |

try {
    final result = api_instance.schedulesListProjectApiProjectsRefEdgeFunctionsSchedulesGet(ref);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->schedulesListProjectApiProjectsRefEdgeFunctionsSchedulesGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **secretDeleteApiProjectsRefEdgeFunctionsSecretsSecretNameDelete**
> Object secretDeleteApiProjectsRefEdgeFunctionsSecretsSecretNameDelete(ref, secretName)

Secret Delete

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final secretName = secretName_example; // String |

try {
    final result = api_instance.secretDeleteApiProjectsRefEdgeFunctionsSecretsSecretNameDelete(ref, secretName);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->secretDeleteApiProjectsRefEdgeFunctionsSecretsSecretNameDelete: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **secretName** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **secretsListApiProjectsRefEdgeFunctionsSecretsGet**
> Object secretsListApiProjectsRefEdgeFunctionsSecretsGet(ref)

Secrets List

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |

try {
    final result = api_instance.secretsListApiProjectsRefEdgeFunctionsSecretsGet(ref);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->secretsListApiProjectsRefEdgeFunctionsSecretsGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **secretsUpsertApiProjectsRefEdgeFunctionsSecretsPut**
> Object secretsUpsertApiProjectsRefEdgeFunctionsSecretsPut(ref, secretsUpdateBody)

Secrets Upsert

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final secretsUpdateBody = SecretsUpdateBody(); // SecretsUpdateBody |

try {
    final result = api_instance.secretsUpsertApiProjectsRefEdgeFunctionsSecretsPut(ref, secretsUpdateBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->secretsUpsertApiProjectsRefEdgeFunctionsSecretsPut: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **secretsUpdateBody** | [**SecretsUpdateBody**](SecretsUpdateBody.md)|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **templatesListApiProjectsRefEdgeFunctionsTemplatesGet**
> Object templatesListApiProjectsRefEdgeFunctionsTemplatesGet(ref)

Templates List

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |

try {
    final result = api_instance.templatesListApiProjectsRefEdgeFunctionsTemplatesGet(ref);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->templatesListApiProjectsRefEdgeFunctionsTemplatesGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **versionsGcApiProjectsRefEdgeFunctionsGcPost**
> Object versionsGcApiProjectsRefEdgeFunctionsGcPost(ref, gcBody)

Versions Gc

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = StudioEdgeFunctionsApi();
final ref = ref_example; // String |
final gcBody = GcBody(); // GcBody |

try {
    final result = api_instance.versionsGcApiProjectsRefEdgeFunctionsGcPost(ref, gcBody);
    print(result);
} catch (e) {
    print('Exception when calling StudioEdgeFunctionsApi->versionsGcApiProjectsRefEdgeFunctionsGcPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **ref** | **String**|  |
 **gcBody** | [**GcBody**](GcBody.md)|  | [optional]

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

