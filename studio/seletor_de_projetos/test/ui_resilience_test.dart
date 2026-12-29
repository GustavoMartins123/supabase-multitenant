import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:seletor_de_projetos/data/api_client.dart';
import 'package:seletor_de_projetos/data/job_repository.dart';
import 'package:seletor_de_projetos/data/project_repository.dart';
import 'package:seletor_de_projetos/dialogs/add_member_dialog.dart';
import 'package:seletor_de_projetos/dialogs/transfer_project_dialog.dart';
import 'package:seletor_de_projetos/models/all_users.dart';
import 'package:seletor_de_projetos/models/job.dart';
import 'package:seletor_de_projetos/models/opaque_api_key.dart';
import 'package:seletor_de_projetos/providers/project_jobs_provider.dart';
import 'package:seletor_de_projetos/providers/project_list_provider.dart';
import 'package:seletor_de_projetos/providers/project_settings_provider.dart';
import 'package:seletor_de_projetos/session.dart';
import 'package:seletor_de_projetos/widgets/project_card.dart';
import 'package:seletor_de_projetos/widgets/project_settings/members_section.dart';
import 'package:seletor_de_projetos/widgets/project_settings/opaque_api_keys_section.dart';
import 'package:seletor_de_projetos/widgets/project_settings/status_section.dart';

const _actorId = '33333333-3333-4333-8333-333333333333';
const _otherUserId = '44444444-4444-4444-8444-444444444444';
const _projectUuid = '11111111-1111-4111-8111-111111111111';
const _tenantUuid = '22222222-2222-4222-8222-222222222222';
const _publicRef = 'abcdefghijklmnopqrst';
const _jobId = '00000000-0000-4000-8000-000000000001';

Map<String, dynamic> _jobPayload({
  String jobId = _jobId,
  String action = 'restart',
  String status = 'queued',
}) =>
    {
      'job_id': jobId,
      'project': 'demo_proj',
      'project_uuid': _projectUuid,
      'public_ref': _publicRef,
      'tenant_uuid': _tenantUuid,
      'created_by': _actorId,
      'action': action,
      'status': status,
      'message': 'Job em andamento',
      'progress': 0,
    };

Map<String, dynamic> _projectPayload({String name = 'demo_proj'}) => {
      'project_uuid': _projectUuid,
      'tenant_uuid': _tenantUuid,
      'name': name,
      'display_name': 'Projeto Demo',
      'public_ref': _publicRef,
      'opaque_api_keys_status': 'active',
      'opaque_api_key_slot_count': 2,
      'automatic_key_rotation_enabled': true,
      'automatic_key_rotation_blocked': false,
      'automatic_key_rotation_lead_days': 7,
      'file_size_limit': '',
      'storage_limit_token': '',
    };

class _PendingWatch {
  _PendingWatch(this.cursor, this.ids, this.cancellation);
  final String? cursor;
  final Set<String> ids;
  final RequestCancellation? cancellation;
  final completer = Completer<JobSnapshot>();
}

class _ControlledJobRepository extends JobRepository {
  final calls = <_PendingWatch>[];

  @override
  Future<JobSnapshot> watch({
    String? cursor,
    Set<String> watchedIds = const {},
    RequestCancellation? cancellation,
  }) async {
    final pending = _PendingWatch(cursor, Set.of(watchedIds), cancellation);
    calls.add(pending);
    return Future.any([
      pending.completer.future,
      if (cancellation != null)
        cancellation.whenCancelled.then<JobSnapshot>(
          (_) => throw const ApiException(ApiFailureKind.cancelled, 'Cancelled'),
        ),
    ]);
  }
}

class _FakeStatusRepository extends ProjectRepository {
  _FakeStatusRepository({
    required this.migration,
    this.migrationError,
  }) : super(client: ApiClient(client: MockClient((_) async => http.Response('{}', 500))));

  final Map<String, dynamic> migration;
  final Object? migrationError;
  final List<String> actionCalls = [];
  final List<List<String>> recreateCalls = [];

  @override
  Future<ProjectActionResult> doAction(String ref, String action) async {
    actionCalls.add(action);
    return ProjectActionResult(message: 'Ação $action ok');
  }

  @override
  Future<dynamic> getFullStatus(String ref) async => {
        'status': 'running',
        'running': 5,
        'total': 5,
      };

  @override
  Future<List<dynamic>> getMembers(String ref) async => [
        {
          'user_id': _actorId,
          'display_name': 'Admin',
          'role': 'admin',
        },
      ];

  @override
  Future<Map<String, dynamic>> fetchOpaqueApiKeyMigration(String ref) async {
    if (migrationError != null) throw migrationError!;
    return migration;
  }

  @override
  Future<List<OpaqueApiKeySlot>> fetchOpaqueApiKeySlots(String ref) async =>
      const [];

  @override
  Future<List<OpaqueApiKeyReveal>> fetchOpaqueApiKeyReveals(String ref) async =>
      const [];

  @override
  Future<ProjectActionResult> recreateServices(
    String ref,
    List<String> services,
  ) async {
    recreateCalls.add(List.of(services));
    return const ProjectActionResult(message: 'Recriado');
  }
}

class _FakeMembersRepository extends ProjectRepository {
  _FakeMembersRepository({required this.members})
      : super(client: ApiClient(client: MockClient((_) async => http.Response('{}', 500))));

  final List<Map<String, dynamic>> members;

  @override
  Future<List<dynamic>> getMembers(String ref) async => members;
}

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    Session()
      ..myId = _actorId
      ..myUsername = 'tester'
      ..myDisplayName = 'Tester'
      ..isSysAdmin = false
      ..setBusy(_publicRef, false);
  });

  group('Job.fromOptionalResponse', () {
    test('parses HTTP 200 deduplicated job payload', () {
      final response = http.Response(
        jsonEncode(_jobPayload(action: 'recreate_services')),
        200,
        headers: const {'content-type': 'application/json'},
      );
      final job = Job.fromOptionalResponse(response);
      expect(job, isNotNull);
      expect(job!.id, _jobId);
      expect(job.action, 'recreate_services');
    });

    test('parses HTTP 202 newly queued job payload', () {
      final response = http.Response(
        jsonEncode(_jobPayload(action: 'start')),
        202,
        headers: const {'content-type': 'application/json'},
      );
      final job = Job.fromOptionalResponse(response);
      expect(job, isNotNull);
      expect(job!.id, _jobId);
      expect(job.action, 'start');
    });

    test('returns null on HTTP 200 without job_id, blank job_id, or non-JSON', () {
      expect(
        Job.fromOptionalResponse(http.Response('{"message":"ok"}', 200)),
        isNull,
      );
      expect(
        Job.fromOptionalResponse(http.Response('{"job_id":"   "}', 200)),
        isNull,
      );
      expect(
        Job.fromOptionalResponse(http.Response('plain text', 200)),
        isNull,
      );
      expect(
        Job.fromOptionalResponse(http.Response('[]', 200)),
        isNull,
      );
    });

    test('throws FormatException on HTTP 202 without job_id', () {
      expect(
        () => Job.fromOptionalResponse(http.Response('{"message":"ok"}', 202)),
        throwsFormatException,
      );
    });

    test('ProjectRepository preserves deduplicated HTTP 200 jobs', () async {
      final client = ApiClient(
        client: MockClient((request) async {
          if (request.url.path.endsWith('/recreate-services')) {
            return http.Response(
              jsonEncode(_jobPayload(action: 'recreate_services')),
              200,
              headers: const {'content-type': 'application/json'},
            );
          }
          return http.Response(
            jsonEncode(_jobPayload(action: 'restart')),
            200,
            headers: const {'content-type': 'application/json'},
          );
        }),
      );
      final repository = ProjectRepository(client: client);
      addTearDown(repository.close);

      final actionResult = await repository.doAction(_publicRef, 'restart');
      expect(actionResult.job, isNotNull);
      expect(actionResult.job!.id, _jobId);

      final recreateResult = await repository.recreateServices(
        _publicRef,
        const ['auth', 'nginx'],
      );
      expect(recreateResult.job, isNotNull);
      expect(recreateResult.job!.action, 'recreate_services');
    });
  });

  group('ProjectJobsNotifier resilience', () {
    test('backoff grows exponentially and caps at 30 seconds', () {
      expect(defaultJobWatchBackoff(0), const Duration(seconds: 1));
      expect(defaultJobWatchBackoff(1), const Duration(seconds: 2));
      expect(defaultJobWatchBackoff(2), const Duration(seconds: 4));
      expect(defaultJobWatchBackoff(3), const Duration(seconds: 8));
      expect(defaultJobWatchBackoff(4), const Duration(seconds: 16));
      expect(defaultJobWatchBackoff(5), const Duration(seconds: 30));
      expect(defaultJobWatchBackoff(10), const Duration(seconds: 30));
    });

    test('recovers automatically from transient watch errors without latching failure', () async {
      binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      final repository = _ControlledJobRepository();
      final recordedAttempts = <int>[];
      final container = ProviderContainer(
        overrides: [
          jobRepositoryProvider.overrideWithValue(repository),
          jobWatchBackoffProvider.overrideWithValue((attempt) {
            recordedAttempts.add(attempt);
            return const Duration(milliseconds: 5);
          }),
        ],
      );
      addTearDown(container.dispose);
      addTearDown(repository.close);

      container.read(projectJobsProvider);
      repository.calls.single.completer
          .complete(JobSnapshot(const [], 'a' * 64));
      await container.read(projectJobsProvider.future);
      await pumpEventQueue(times: 5);

      const trackedJob = Job(
        _jobId,
        project: 'demo_proj',
        publicRef: _publicRef,
        createdBy: _actorId,
        action: 'start',
        status: 'queued',
      );
      final waitFuture = container.read(projectJobsProvider.notifier).waitFor(
            trackedJob,
            project: _publicRef,
            action: 'start',
            createdBy: _actorId,
          );
      await pumpEventQueue(times: 5);

      repository.calls.last.completer.completeError(
        const ApiException(ApiFailureKind.server, 'HTTP 502', statusCode: 502),
      );
      await Future<void>.delayed(const Duration(milliseconds: 20));
      await pumpEventQueue(times: 5);

      expect(recordedAttempts, [0]);
      expect(container.read(projectJobsProvider).hasError, isFalse);

      repository.calls.last.completer.completeError(
        const FormatException('Snapshot truncado'),
      );
      await Future<void>.delayed(const Duration(milliseconds: 20));
      await pumpEventQueue(times: 5);

      expect(recordedAttempts, [0, 1]);
      expect(container.read(projectJobsProvider).hasError, isFalse);

      const finishedJob = Job(
        _jobId,
        project: 'demo_proj',
        publicRef: _publicRef,
        createdBy: _actorId,
        action: 'start',
        status: 'done',
        progress: 100,
      );
      repository.calls.last.completer.complete(
        JobSnapshot(const [finishedJob], 'b' * 64),
      );
      final result = await waitFuture;
      expect(result.ok, isTrue);
    });

    test('refresh awaits fresh snapshot so state.hasError is cleared on return', () async {
      binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      final repository = _ControlledJobRepository();
      final container = ProviderContainer(
        overrides: [
          jobRepositoryProvider.overrideWithValue(repository),
          jobWatchBackoffProvider.overrideWithValue(
            (_) => const Duration(seconds: 30),
          ),
        ],
      );
      addTearDown(container.dispose);
      addTearDown(repository.close);

      container.read(projectJobsProvider);
      repository.calls.single.completer
          .complete(JobSnapshot(const [], 'a' * 64));
      await container.read(projectJobsProvider.future);
      await pumpEventQueue(times: 5);

      repository.calls.last.completer.completeError(
        const ApiException(ApiFailureKind.unauthorized, 'Expired', statusCode: 401),
      );
      await pumpEventQueue(times: 5);
      expect(container.read(projectJobsProvider).hasError, isTrue);

      var refreshDone = false;
      final refreshFuture = container
          .read(projectJobsProvider.notifier)
          .refresh()
          .then((_) => refreshDone = true);
      await pumpEventQueue(times: 5);
      expect(refreshDone, isFalse);

      repository.calls.last.completer
          .complete(JobSnapshot(const [], 'c' * 64));
      await refreshFuture;
      expect(refreshDone, isTrue);
      expect(container.read(projectJobsProvider).hasError, isFalse);
    });

    test('refresh during initial permanent auth failure resolves with error instead of hanging', () async {
      binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      final repository = _ControlledJobRepository();
      final container = ProviderContainer(
        overrides: [
          jobRepositoryProvider.overrideWithValue(repository),
          jobWatchBackoffProvider.overrideWithValue(
            (_) => const Duration(seconds: 30),
          ),
        ],
      );
      addTearDown(container.dispose);
      addTearDown(repository.close);

      container.read(projectJobsProvider);
      await pumpEventQueue(times: 5);
      final refreshFuture = container.read(projectJobsProvider.notifier).refresh();
      final expectation = expectLater(
        refreshFuture,
        throwsA(
          isA<ApiException>().having(
            (e) => e.kind,
            'kind',
            ApiFailureKind.forbidden,
          ),
        ),
      );
      repository.calls.single.completer.completeError(
        const ApiException(ApiFailureKind.forbidden, 'Forbidden', statusCode: 403),
      );
      await expectation;
      expect(container.read(projectJobsProvider).hasError, isTrue);
    });

    test('concurrent refresh calls both wait until fresh snapshot finishes', () async {
      binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      final repository = _ControlledJobRepository();
      final container = ProviderContainer(
        overrides: [
          jobRepositoryProvider.overrideWithValue(repository),
          jobWatchBackoffProvider.overrideWithValue(
            (_) => const Duration(seconds: 30),
          ),
        ],
      );
      addTearDown(container.dispose);
      addTearDown(repository.close);

      container.read(projectJobsProvider);
      repository.calls.single.completer
          .complete(JobSnapshot(const [], 'a' * 64));
      await container.read(projectJobsProvider.future);
      await pumpEventQueue(times: 5);

      var firstDone = false;
      var secondDone = false;
      final first = container
          .read(projectJobsProvider.notifier)
          .refresh()
          .then((_) => firstDone = true);
      await pumpEventQueue(times: 5);
      final second = container
          .read(projectJobsProvider.notifier)
          .refresh()
          .then((_) => secondDone = true);
      await pumpEventQueue(times: 5);

      expect(firstDone, isFalse);
      expect(secondDone, isFalse);

      repository.calls.last.completer
          .complete(JobSnapshot(const [], 'd' * 64));
      await Future.wait([first, second]);

      expect(firstDone, isTrue);
      expect(secondDone, isTrue);
      expect(container.read(projectJobsProvider).hasError, isFalse);
    });
  });

  group('ProjectCard without serverDomain', () {
    testWidgets('renders disabled URL state without throwing StateError', (tester) async {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            projectRepositoryProvider.overrideWithValue(
              ProjectRepository(
                client: ApiClient(
                  client: MockClient((request) async {
                    if (request.url.path.endsWith('/collaboration')) {
                      return http.Response(
                        jsonEncode({'notes': [], 'tags': [], 'assigned_tags': []}),
                        200,
                        headers: const {'content-type': 'application/json'},
                      );
                    }
                    return http.Response('{}', 200);
                  }),
                ),
              ),
            ),
          ],
          child: MaterialApp(
            home: Scaffold(
              body: SizedBox(
                width: 380,
                height: 280,
                child: ProjectCard(
                  refKey: _publicRef,
                  technicalName: 'demo_proj',
                  displayName: 'Projeto Demo',
                  opaqueApiKeysStatus: 'active',
                  opaqueApiKeySlotCount: 2,
                  initialStatus: 'running',
                  serverDomain: null,
                  isFavorite: false,
                  automaticKeyRotationEnabled: true,
                  automaticKeyRotationBlocked: false,
                  automaticKeyRotationLeadDays: 7,
                  onTap: () {},
                  onDeleted: () {},
                  onDuplicate: () {},
                  onToggleFavorite: () {},
                ),
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(tester.takeException(), isNull);
      expect(find.text('URL do servidor indisponível'), findsOneWidget);
      expect(find.byTooltip('URL indisponível'), findsOneWidget);
      final inkWell = tester.widget<InkWell>(
        find.descendant(
          of: find.byTooltip('URL indisponível'),
          matching: find.byType(InkWell),
        ),
      );
      expect(inkWell.onTap, isNull);
    });
  });

  group('Dialogs keep open on failure', () {
    testWidgets('TransferProjectDialog stays open on error and closes on success', (tester) async {
      var shouldFail = true;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => ElevatedButton(
                onPressed: () => showDialog<void>(
                  context: context,
                  builder: (_) => TransferProjectDialog(
                    projectName: _publicRef,
                    loadAvailableUsers: (_) async => [
                      AvailableUser(
                        userId: _otherUserId,
                        username: 'alice',
                        displayName: 'Alice',
                        isActive: true,
                        status: 'available',
                      ),
                    ],
                    onTransfer: (_) async {
                      if (shouldFail) {
                        throw const ApiException(
                          ApiFailureKind.server,
                          'Falha interna 500',
                          statusCode: 500,
                        );
                      }
                    },
                  ),
                ),
                child: const Text('Abrir'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('Abrir'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Alice'));
      await tester.pumpAndSettle();

      await tester.tap(find.text('Transferir'));
      await tester.pumpAndSettle();

      expect(find.byType(TransferProjectDialog), findsOneWidget);
      expect(find.textContaining('Falha interna 500'), findsOneWidget);

      shouldFail = false;
      await tester.tap(find.text('Transferir'));
      await tester.pumpAndSettle();

      expect(find.byType(TransferProjectDialog), findsNothing);
    });

    testWidgets('AddMemberDialog stays open on error and closes on success', (tester) async {
      var shouldFail = true;
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            availableUsersProvider(_publicRef).overrideWith(
              (ref) async => [
                AvailableUserShort(
                  userId: _otherUserId,
                  displayName: 'Bob',
                ),
              ],
            ),
          ],
          child: MaterialApp(
            home: Scaffold(
              body: Builder(
                builder: (context) => ElevatedButton(
                  onPressed: () => showDialog<void>(
                    context: context,
                    builder: (_) => AddMemberDialog(
                      projectRef: _publicRef,
                      onAdd: (_, __) async {
                        if (shouldFail) {
                          throw const ApiException(
                            ApiFailureKind.conflict,
                            'Conflito ao adicionar',
                            statusCode: 409,
                          );
                        }
                      },
                    ),
                  ),
                  child: const Text('Abrir'),
                ),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('Abrir'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Bob'));
      await tester.pumpAndSettle();

      await tester.tap(find.text('Adicionar'));
      await tester.pumpAndSettle();

      expect(find.byType(AddMemberDialog), findsOneWidget);
      expect(find.textContaining('Conflito ao adicionar'), findsOneWidget);

      shouldFail = false;
      await tester.tap(find.text('Adicionar'));
      await tester.pumpAndSettle();

      expect(find.byType(AddMemberDialog), findsNothing);
    });
  });

  group('IssuedOpaqueApiKeyDialog clipboard failure fallback', () {
    testWidgets('shows fallback error and closes via Fechar when clipboard throws', (tester) async {
      final messenger = TestDefaultBinaryMessengerBinding
          .instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') {
          throw PlatformException(code: 'denied', message: 'Clipboard denied');
        }
        return null;
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
      );

      const issued = IssuedOpaqueApiKey(
        slotId: 'slot-1',
        keyId: 'key-1',
        kind: 'publishable',
        tokenHint: 'sb_publishable_...hint',
        apiKey: 'sb_publishable_secret_value_for_test',
        status: 'active',
        activateAt: null,
        expiresAt: null,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => ElevatedButton(
                onPressed: () => showDialog<void>(
                  context: context,
                  barrierDismissible: false,
                  builder: (_) => IssuedOpaqueApiKeyDialog(
                    issued: issued,
                    formattedExpiration: 'Lifetime da credencial: Não expira',
                  ),
                ),
                child: const Text('Mostrar chave'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('Mostrar chave'));
      await tester.pumpAndSettle();

      await tester.tap(find.text('Copiar e fechar'));
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('issued-opaque-api-key-dialog')),
        findsOneWidget,
      );
      expect(
        find.textContaining('Não foi possível copiar automaticamente'),
        findsOneWidget,
      );

      await tester.tap(find.text('Fechar'));
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('issued-opaque-api-key-dialog')),
        findsNothing,
      );
    });
  });

  group('StatusSection legacy recreate guard', () {
    testWidgets('disables full recreate immediately when opaqueGatewayReady is false', (tester) async {
      final repository = _FakeStatusRepository(
        migration: const {'status': 'legacy', 'gateway_ready_at': null},
      );
      addTearDown(repository.close);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [projectRepositoryProvider.overrideWithValue(repository)],
          child: const MaterialApp(
            home: Scaffold(
              body: StatusSection(
                projectRef: _publicRef,
                opaqueGatewayReady: false,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(
        find.textContaining('cutover coordenado do gateway opaco'),
        findsOneWidget,
      );
      final recreateInk = tester.widget<InkWell>(
        find.ancestor(
          of: find.text('Recreate'),
          matching: find.byType(InkWell),
        ),
      );
      expect(recreateInk.onTap, isNull);
      expect(repository.recreateCalls, isEmpty);
    });

    testWidgets('blocks full recreate for legacy project on lazy verification without fallback', (tester) async {
      final repository = _FakeStatusRepository(
        migration: const {'status': 'legacy', 'gateway_ready_at': null},
      );
      addTearDown(repository.close);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [projectRepositoryProvider.overrideWithValue(repository)],
          child: const MaterialApp(
            home: Scaffold(
              body: StatusSection(projectRef: _publicRef),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.text('Recreate'));
      await tester.pumpAndSettle();

      expect(
        find.textContaining('cutover coordenado do gateway opaco'),
        findsWidgets,
      );
      final recreateInk = tester.widget<InkWell>(
        find.ancestor(
          of: find.text('Recreate'),
          matching: find.byType(InkWell),
        ),
      );
      expect(recreateInk.onTap, isNull);
      expect(repository.recreateCalls, isEmpty);
    });

    testWidgets('fails closed when migration state cannot be loaded', (tester) async {
      final repository = _FakeStatusRepository(
        migration: const {},
        migrationError: const ApiException(
          ApiFailureKind.server,
          'HTTP 500',
          statusCode: 500,
        ),
      );
      addTearDown(repository.close);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [projectRepositoryProvider.overrideWithValue(repository)],
          child: const MaterialApp(
            home: Scaffold(
              body: StatusSection(projectRef: _publicRef),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.text('Recreate'));
      await tester.pumpAndSettle();

      expect(
        find.textContaining('não foi possível verificar o cutover'),
        findsWidgets,
      );
      final recreateInk = tester.widget<InkWell>(
        find.ancestor(
          of: find.text('Recreate'),
          matching: find.byType(InkWell),
        ),
      );
      expect(recreateInk.onTap, isNull);
      expect(repository.recreateCalls, isEmpty);
    });

    testWidgets('keeps Start, Stop, and Restart enabled on legacy projects while blocking Recreate', (tester) async {
      final repository = _FakeStatusRepository(
        migration: const {'status': 'legacy', 'gateway_ready_at': null},
      );
      addTearDown(repository.close);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [projectRepositoryProvider.overrideWithValue(repository)],
          child: const MaterialApp(
            home: Scaffold(
              body: StatusSection(
                projectRef: _publicRef,
                opaqueGatewayReady: false,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      for (final entry in [('Start', 'start'), ('Stop', 'stop'), ('Restart', 'restart')]) {
        await tester.tap(find.text(entry.$1));
        await tester.pumpAndSettle();
      }
      expect(repository.actionCalls, ['start', 'stop', 'restart']);
      final recreateInk = tester.widget<InkWell>(
        find.ancestor(
          of: find.text('Recreate'),
          matching: find.byType(InkWell),
        ),
      );
      expect(recreateInk.onTap, isNull);
      expect(repository.recreateCalls, isEmpty);
    });

    testWidgets('allows full recreate including nginx once gateway is ready', (tester) async {
      final repository = _FakeStatusRepository(
        migration: const {
          'status': 'active',
          'gateway_ready_at': '2026-12-01T00:00:00Z',
        },
      );
      addTearDown(repository.close);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [projectRepositoryProvider.overrideWithValue(repository)],
          child: const MaterialApp(
            home: Scaffold(
              body: StatusSection(projectRef: _publicRef),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(
        find.textContaining('cutover coordenado do gateway opaco'),
        findsNothing,
      );
      await tester.tap(find.text('Recreate'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Recriar'));
      await tester.pumpAndSettle();

      expect(repository.recreateCalls, [
        ['auth', 'rest', 'storage', 'nginx', 'meta'],
      ]);
    });
  });

  group('MembersSection global admin access', () {
    testWidgets('shows add and remove controls for global admin outside project admin role', (tester) async {
      Session().isSysAdmin = true;
      final repository = _FakeMembersRepository(
        members: const [
          {
            'user_id': _otherUserId,
            'display_name': 'Membro Regular',
            'role': 'member',
          },
        ],
      );
      addTearDown(repository.close);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [projectRepositoryProvider.overrideWithValue(repository)],
          child: const MaterialApp(
            home: Scaffold(
              body: MembersSection(projectRef: _publicRef),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Adicionar'), findsOneWidget);
      expect(find.byTooltip('Remover'), findsOneWidget);
    });

    testWidgets('hides add and remove controls for regular member', (tester) async {
      Session().isSysAdmin = false;
      final repository = _FakeMembersRepository(
        members: const [
          {
            'user_id': _actorId,
            'display_name': 'Eu',
            'role': 'member',
          },
          {
            'user_id': _otherUserId,
            'display_name': 'Outro Membro',
            'role': 'member',
          },
        ],
      );
      addTearDown(repository.close);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [projectRepositoryProvider.overrideWithValue(repository)],
          child: const MaterialApp(
            home: Scaffold(
              body: MembersSection(projectRef: _publicRef),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Adicionar'), findsNothing);
      expect(find.byTooltip('Remover'), findsNothing);
    });
  });

  group('ProjectListNotifier cancellation race', () {
    test('ignores cancelled superseded refresh instead of overwriting state with error', () async {
      final firstCompleter = Completer<List<Map<String, dynamic>>>();
      final secondCompleter = Completer<List<Map<String, dynamic>>>();
      var callCount = 0;

      final repository = ProjectRepository(
        client: ApiClient(
          client: MockClient((request) async {
            callCount++;
            if (callCount == 1) {
              return http.Response(
                jsonEncode([_projectPayload(name: 'initial_proj')]),
                200,
                headers: const {'content-type': 'application/json'},
              );
            }
            if (callCount == 2) {
              final data = await firstCompleter.future;
              return http.Response(
                jsonEncode(data),
                200,
                headers: const {'content-type': 'application/json'},
              );
            }
            final data = await secondCompleter.future;
            return http.Response(
              jsonEncode(data),
              200,
              headers: const {'content-type': 'application/json'},
            );
          }),
        ),
      );
      addTearDown(repository.close);

      final container = ProviderContainer(
        overrides: [projectRepositoryProvider.overrideWithValue(repository)],
      );
      addTearDown(container.dispose);

      await container.read(projectListProvider.future);
      final notifier = container.read(projectListProvider.notifier);

      final firstRefresh = notifier.refresh();
      final secondRefresh = notifier.refresh();

      secondCompleter.complete([_projectPayload(name: 'fresh_proj')]);
      await secondRefresh;

      firstCompleter.completeError(
        const ApiException(ApiFailureKind.cancelled, 'Superseded'),
      );
      await firstRefresh;

      final current = container.read(projectListProvider);
      expect(current.hasError, isFalse);
      expect(current.requireValue.single['name'], 'fresh_proj');
    });
  });
}
