# projects_api_client.api.ProjectsApi

## Load the API package
```dart
import 'package:projects_api_client/api.dart';
```

All URIs are relative to *http://localhost*

Method | HTTP request | Description
------------- | ------------- | -------------
[**createProjectApiProjectsPost**](ProjectsApi.md#createprojectapiprojectspost) | **POST** /api/projects | Create Project
[**deleteProjectApiProjectsProjectRefDelete**](ProjectsApi.md#deleteprojectapiprojectsprojectrefdelete) | **DELETE** /api/projects/{project_ref} | Delete Project
[**duplicateProjectApiProjectsDuplicatePost**](ProjectsApi.md#duplicateprojectapiprojectsduplicatepost) | **POST** /api/projects/duplicate | Duplicate Project
[**listProjectsApiProjectsGet**](ProjectsApi.md#listprojectsapiprojectsget) | **GET** /api/projects | List Projects


# **createProjectApiProjectsPost**
> QueuedJobResponse createProjectApiProjectsPost(newProject)

Create Project

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = ProjectsApi();
final newProject = NewProject(); // NewProject |

try {
    final result = api_instance.createProjectApiProjectsPost(newProject);
    print(result);
} catch (e) {
    print('Exception when calling ProjectsApi->createProjectApiProjectsPost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **newProject** | [**NewProject**](NewProject.md)|  |

### Return type

[**QueuedJobResponse**](QueuedJobResponse.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **deleteProjectApiProjectsProjectRefDelete**
> QueuedJobResponse deleteProjectApiProjectsProjectRefDelete(projectRef, xStepUpToken)

Delete Project

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = ProjectsApi();
final projectRef = projectRef_example; // String |
final xStepUpToken = xStepUpToken_example; // String |

try {
    final result = api_instance.deleteProjectApiProjectsProjectRefDelete(projectRef, xStepUpToken);
    print(result);
} catch (e) {
    print('Exception when calling ProjectsApi->deleteProjectApiProjectsProjectRefDelete: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **projectRef** | **String**|  |
 **xStepUpToken** | **String**|  | [optional]

### Return type

[**QueuedJobResponse**](QueuedJobResponse.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **duplicateProjectApiProjectsDuplicatePost**
> QueuedJobResponse duplicateProjectApiProjectsDuplicatePost(duplicateProject)

Duplicate Project

Duplica um projeto existente. - Valida acesso do usuário ao projeto original - Cria registro no banco - Dispara job em background para executar script de duplicação

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = ProjectsApi();
final duplicateProject = DuplicateProject(); // DuplicateProject |

try {
    final result = api_instance.duplicateProjectApiProjectsDuplicatePost(duplicateProject);
    print(result);
} catch (e) {
    print('Exception when calling ProjectsApi->duplicateProjectApiProjectsDuplicatePost: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **duplicateProject** | [**DuplicateProject**](DuplicateProject.md)|  |

### Return type

[**QueuedJobResponse**](QueuedJobResponse.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: application/json
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **listProjectsApiProjectsGet**
> List<ProjectListItem> listProjectsApiProjectsGet(includeStatus)

List Projects

### Example
```dart
import 'package:projects_api_client/api.dart';

final api_instance = ProjectsApi();
final includeStatus = true; // bool |

try {
    final result = api_instance.listProjectsApiProjectsGet(includeStatus);
    print(result);
} catch (e) {
    print('Exception when calling ProjectsApi->listProjectsApiProjectsGet: $e\n');
}
```

### Parameters

Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **includeStatus** | **bool**|  | [optional] [default to false]

### Return type

[**List<ProjectListItem>**](ProjectListItem.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

