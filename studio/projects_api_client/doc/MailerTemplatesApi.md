# projects_api_client.api.MailerTemplatesApi

## Load the API package
```dart
import 'package:projects_api_client/api.dart';
```

All URIs are relative to *http://localhost*

Method | HTTP request | Description
------------- | ------------- | -------------
[**deleteTemplateApiProjectsProjectRefMailerTemplatesKindDelete**](MailerTemplatesApi.md#deletetemplateapiprojectsprojectrefmailertemplateskinddelete) | **DELETE** /api/projects/{project_ref}/mailer-templates/{kind} | Delete Template
[**historyApiProjectsProjectRefMailerTemplatesKindHistoryGet**](MailerTemplatesApi.md#historyapiprojectsprojectrefmailertemplateskindhistoryget) | **GET** /api/projects/{project_ref}/mailer-templates/{kind}/history | History
[**historyVersionApiProjectsProjectRefMailerTemplatesKindHistoryVersionGet**](MailerTemplatesApi.md#historyversionapiprojectsprojectrefmailertemplateskindhistoryversionget) | **GET** /api/projects/{project_ref}/mailer-templates/{kind}/history/{version} | History Version
[**listTemplatesApiProjectsProjectRefMailerTemplatesGet**](MailerTemplatesApi.md#listtemplatesapiprojectsprojectrefmailertemplatesget) | **GET** /api/projects/{project_ref}/mailer-templates | List Templates
[**previewApiProjectsProjectRefMailerTemplatesKindPreviewPost**](MailerTemplatesApi.md#previewapiprojectsprojectrefmailertemplateskindpreviewpost) | **POST** /api/projects/{project_ref}/mailer-templates/{kind}/preview | Preview
[**publishApiProjectsProjectRefMailerTemplatesKindPublishPost**](MailerTemplatesApi.md#publishapiprojectsprojectrefmailertemplateskindpublishpost) | **POST** /api/projects/{project_ref}/mailer-templates/{kind}/publish | Publish
[**saveTemplateApiProjectsProjectRefMailerTemplatesKindPut**](MailerTemplatesApi.md#savetemplateapiprojectsprojectrefmailertemplateskindput) | **PUT** /api/projects/{project_ref}/mailer-templates/{kind} | Save Template


# **deleteTemplateApiProjectsProjectRefMailerTemplatesKindDelete**
> Object deleteTemplateApiProjectsProjectRefMailerTemplatesKindDelete(projectRef, kind)

Delete Template

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = MailerTemplatesApi();
final projectRef = projectRef_example; // String |
final kind = kind_example; // String |

try {
    final result = api_instance.deleteTemplateApiProjectsProjectRefMailerTemplatesKindDelete(projectRef, kind);
    print(result);
} catch (e) {
    print('Exception when calling MailerTemplatesApi->deleteTemplateApiProjectsProjectRefMailerTemplatesKindDelete: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **projectRef** | **String**|  |
 **kind** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **historyApiProjectsProjectRefMailerTemplatesKindHistoryGet**
> Object historyApiProjectsProjectRefMailerTemplatesKindHistoryGet(projectRef, kind)

History

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = MailerTemplatesApi();
final projectRef = projectRef_example; // String |
final kind = kind_example; // String |

try {
    final result = api_instance.historyApiProjectsProjectRefMailerTemplatesKindHistoryGet(projectRef, kind);
    print(result);
} catch (e) {
    print('Exception when calling MailerTemplatesApi->historyApiProjectsProjectRefMailerTemplatesKindHistoryGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **projectRef** | **String**|  |
 **kind** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **historyVersionApiProjectsProjectRefMailerTemplatesKindHistoryVersionGet**
> Object historyVersionApiProjectsProjectRefMailerTemplatesKindHistoryVersionGet(projectRef, kind, version)

History Version

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = MailerTemplatesApi();
final projectRef = projectRef_example; // String |
final kind = kind_example; // String |
final version = 56; // int |

try {
    final result = api_instance.historyVersionApiProjectsProjectRefMailerTemplatesKindHistoryVersionGet(projectRef, kind, version);
    print(result);
} catch (e) {
    print('Exception when calling MailerTemplatesApi->historyVersionApiProjectsProjectRefMailerTemplatesKindHistoryVersionGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **projectRef** | **String**|  |
 **kind** | **String**|  |
 **version** | **int**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **listTemplatesApiProjectsProjectRefMailerTemplatesGet**
> Object listTemplatesApiProjectsProjectRefMailerTemplatesGet(projectRef)

List Templates

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = MailerTemplatesApi();
final projectRef = projectRef_example; // String |

try {
    final result = api_instance.listTemplatesApiProjectsProjectRefMailerTemplatesGet(projectRef);
    print(result);
} catch (e) {
    print('Exception when calling MailerTemplatesApi->listTemplatesApiProjectsProjectRefMailerTemplatesGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **projectRef** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **previewApiProjectsProjectRefMailerTemplatesKindPreviewPost**
> Object previewApiProjectsProjectRefMailerTemplatesKindPreviewPost(projectRef, kind)

Preview

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = MailerTemplatesApi();
final projectRef = projectRef_example; // String |
final kind = kind_example; // String |

try {
    final result = api_instance.previewApiProjectsProjectRefMailerTemplatesKindPreviewPost(projectRef, kind);
    print(result);
} catch (e) {
    print('Exception when calling MailerTemplatesApi->previewApiProjectsProjectRefMailerTemplatesKindPreviewPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **projectRef** | **String**|  |
 **kind** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **publishApiProjectsProjectRefMailerTemplatesKindPublishPost**
> Object publishApiProjectsProjectRefMailerTemplatesKindPublishPost(projectRef, kind)

Publish

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = MailerTemplatesApi();
final projectRef = projectRef_example; // String |
final kind = kind_example; // String |

try {
    final result = api_instance.publishApiProjectsProjectRefMailerTemplatesKindPublishPost(projectRef, kind);
    print(result);
} catch (e) {
    print('Exception when calling MailerTemplatesApi->publishApiProjectsProjectRefMailerTemplatesKindPublishPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **projectRef** | **String**|  |
 **kind** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **saveTemplateApiProjectsProjectRefMailerTemplatesKindPut**
> Object saveTemplateApiProjectsProjectRefMailerTemplatesKindPut(projectRef, kind)

Save Template

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = MailerTemplatesApi();
final projectRef = projectRef_example; // String |
final kind = kind_example; // String |

try {
    final result = api_instance.saveTemplateApiProjectsProjectRefMailerTemplatesKindPut(projectRef, kind);
    print(result);
} catch (e) {
    print('Exception when calling MailerTemplatesApi->saveTemplateApiProjectsProjectRefMailerTemplatesKindPut: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **projectRef** | **String**|  |
 **kind** | **String**|  |

### Return type

[**Object**](Object.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

