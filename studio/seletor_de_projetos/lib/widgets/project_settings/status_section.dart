import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../providers/project_settings_provider.dart';
import '../../providers/project_jobs_provider.dart';
import '../../providers/opaque_api_keys_provider.dart';
import '../../data/project_repository.dart';
import '../../models/job.dart';
import '../../supabase_colors.dart';
import '../action_button.dart';
import '../section_widget.dart';
import '../error_box.dart';
import '../../session.dart';
import '../../models/project_member.dart';

class StatusSection extends ConsumerStatefulWidget {
  final String projectRef;
  final bool? opaqueGatewayReady;

  const StatusSection({
    super.key,
    required this.projectRef,
    this.opaqueGatewayReady,
  });

  @override
  ConsumerState<StatusSection> createState() => _StatusSectionState();
}

class _StatusSectionState extends ConsumerState<StatusSection> {
  bool _busy = false;
  bool? _verifiedOpaqueGatewayReady;
  bool _verificationFailed = false;
  bool _verifyingGateway = false;

  @override
  void initState() {
    super.initState();
    _busy = Session().isBusy(widget.projectRef);
    Session().busyListenable.addListener(_onBusyChanged);
  }

  @override
  void dispose() {
    Session().busyListenable.removeListener(_onBusyChanged);
    super.dispose();
  }

  void _onBusyChanged() {
    final newBusy = Session().isBusy(widget.projectRef);
    if (newBusy != _busy) {
      setState(() => _busy = newBusy);
    }
  }

  static bool _migrationReady(Map<String, dynamic> migration) {
    final status = migration['status'];
    if (migration.containsKey('gateway_ready_at')) {
      final readyAt = migration['gateway_ready_at'];
      return status == 'active' &&
          readyAt != null &&
          readyAt.toString().isNotEmpty;
    }
    return status == 'active';
  }

  bool? _isOpaqueGatewayReady(AsyncValue<OpaqueApiKeysState>? opaqueState) {
    if (opaqueState != null) {
      if (opaqueState.isLoading) return null;
      if (opaqueState.hasError) return false;
      return _migrationReady(opaqueState.requireValue.migration);
    }
    if (_verifiedOpaqueGatewayReady != null) {
      return _verifiedOpaqueGatewayReady;
    }
    return widget.opaqueGatewayReady;
  }

  static const _legacyRecreateMessage =
      'Recriação completa bloqueada: este projeto legado exige o cutover '
      'coordenado do gateway opaco na aba Chaves antes de recriar todos os '
      'serviços.';

  static const _unverifiedRecreateMessage =
      'Recriação completa bloqueada: não foi possível verificar o cutover do '
      'gateway opaco.';

  @override
  Widget build(BuildContext context) {
    final statusAsync = ref.watch(projectStatusProvider(widget.projectRef));
    final membersAsync = ref.watch(projectMembersProvider(widget.projectRef));
    final activeJob = ref.watch(activeProjectJobProvider(widget.projectRef));
    final busy = _busy || _verifyingGateway || activeJob != null;

    final myId = Session().myId;
    final myRole = membersAsync.value
            ?.firstWhere(
              (m) => m.userId == myId,
              orElse: () => ProjectMember(userId: '', role: 'member'),
            )
            .role ??
        'member';
    final canManageProject = myRole == 'admin' || Session().isSysAdmin;
    final opaqueProvider = opaqueApiKeysProvider(widget.projectRef);
    final opaqueState = canManageProject && ref.exists(opaqueProvider)
        ? ref.watch(opaqueProvider)
        : null;
    final opaqueGatewayReady = _isOpaqueGatewayReady(opaqueState);
    final gatewayCheckError =
        opaqueState?.hasError == true || _verificationFailed;

    return SectionWidget(
      title: 'STATUS',
      child: statusAsync.when(
        loading: () => const Center(
          child: Padding(
            padding: EdgeInsets.all(20),
            child: SizedBox(
              width: 24,
              height: 24,
              child: CircularProgressIndicator(
                strokeWidth: 2,
                color: SupabaseColors.brand,
              ),
            ),
          ),
        ),
        error: (err, _) => ErrorBox(message: 'Erro ao obter status: $err'),
        data: (st) {
          final isRunning = st.status == 'running';
          return Column(
            children: [
              Row(
                children: [
                  Container(
                    width: 10,
                    height: 10,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: isRunning
                          ? SupabaseColors.success
                          : SupabaseColors.error,
                      boxShadow: [
                        BoxShadow(
                          color: (isRunning
                                  ? SupabaseColors.success
                                  : SupabaseColors.error)
                              .withValues(alpha: 0.5),
                          blurRadius: 8,
                          spreadRadius: 2,
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          st.status.toUpperCase(),
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w600,
                            color: isRunning
                                ? SupabaseColors.success
                                : SupabaseColors.error,
                          ),
                        ),
                        Text(
                          '${st.running}/${st.total} containers ativos',
                          style: const TextStyle(
                            fontSize: 12,
                            color: SupabaseColors.textMuted,
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
              if (activeJob != null) ...[
                const SizedBox(height: 14),
                _buildJobProgress(activeJob),
              ],
              if (canManageProject) ...[
                const SizedBox(height: 16),
                Row(
                  children: [
                    Expanded(
                      child: ActionButton(
                        icon: Icons.play_arrow_rounded,
                        label: 'Start',
                        color: SupabaseColors.success,
                        onPressed: busy ? null : () => _doAction('start'),
                        busy: busy,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: ActionButton(
                        icon: Icons.stop_rounded,
                        label: 'Stop',
                        color: SupabaseColors.error,
                        onPressed: busy ? null : () => _doAction('stop'),
                        busy: busy,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: ActionButton(
                        icon: Icons.restart_alt_rounded,
                        label: 'Restart',
                        color: SupabaseColors.info,
                        onPressed: busy ? null : () => _doAction('restart'),
                        busy: busy,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: ActionButton(
                        icon: Icons.refresh_rounded,
                        label: 'Recreate',
                        color: SupabaseColors.warning,
                        onPressed: busy || opaqueGatewayReady == false
                            ? null
                            : () => _doRecreate(),
                        busy: busy,
                      ),
                    ),
                  ],
                ),
                if (opaqueGatewayReady == false) ...[
                  const SizedBox(height: 10),
                  Text(
                    gatewayCheckError
                        ? _unverifiedRecreateMessage
                        : _legacyRecreateMessage,
                    style: const TextStyle(
                      color: SupabaseColors.warning,
                      fontSize: 11,
                    ),
                  ),
                ],
              ],
            ],
          );
        },
      ),
    );
  }

  Widget _buildJobProgress(Job job) {
    final progress = job.progress?.clamp(0, 100);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: SupabaseColors.brand.withValues(alpha: 0.08),
        borderRadius: BorderRadius.circular(6),
        border: Border.all(
          color: SupabaseColors.brand.withValues(alpha: 0.25),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  job.message ?? 'Processando operação do projeto…',
                  style: const TextStyle(
                    color: SupabaseColors.textSecondary,
                    fontSize: 11,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Text(
                progress == null ? '…' : '$progress%',
                style: const TextStyle(
                  color: SupabaseColors.brand,
                  fontSize: 11,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          ClipRRect(
            borderRadius: BorderRadius.circular(999),
            child: LinearProgressIndicator(
              value: progress == null ? null : progress / 100,
              minHeight: 5,
              backgroundColor: SupabaseColors.bg300,
              color: SupabaseColors.brand,
            ),
          ),
        ],
      ),
    );
  }

  void _doAction(String action) async {
    final tracker = Session();
    if (tracker.isBusy(widget.projectRef)) return;

    tracker.setBusy(widget.projectRef, true);
    try {
      final result = await ref
          .read(projectRepositoryProvider)
          .doAction(widget.projectRef, action);
      final job = result.job;

      if (job != null) {
        final waited = await ref.read(projectJobsProvider.notifier).waitFor(
              job,
              project: widget.projectRef,
              action: action,
            );
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text(
                waited.message ??
                    (waited.ok
                        ? 'Ação $action executada'
                        : 'Falha ao executar $action'),
              ),
              backgroundColor:
                  waited.ok ? SupabaseColors.success : SupabaseColors.error,
            ),
          );
        }
      } else if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(result.message ?? 'Ação $action executada'),
            backgroundColor: SupabaseColors.success,
          ),
        );
      }
      if (mounted) {
        ref.invalidate(projectStatusProvider(widget.projectRef));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Erro: $e'),
            backgroundColor: SupabaseColors.error,
          ),
        );
      }
    } finally {
      tracker.setBusy(widget.projectRef, false);
    }
  }

  Future<bool> _ensureOpaqueGatewayReady() async {
    final opaqueProvider = opaqueApiKeysProvider(widget.projectRef);
    final opaqueState =
        ref.exists(opaqueProvider) ? ref.read(opaqueProvider) : null;
    final known = _isOpaqueGatewayReady(opaqueState);
    if (known != null) {
      if (!known && mounted) {
        final hasError = opaqueState?.hasError == true || _verificationFailed;
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              hasError ? _unverifiedRecreateMessage : _legacyRecreateMessage,
            ),
            backgroundColor: SupabaseColors.warning,
          ),
        );
      }
      return known;
    }

    if (mounted) {
      setState(() {
        _verifyingGateway = true;
        _verificationFailed = false;
      });
    }
    try {
      final migration = await ref
          .read(projectRepositoryProvider)
          .fetchOpaqueApiKeyMigration(widget.projectRef);
      final ready = _migrationReady(migration);
      if (mounted) {
        setState(() {
          _verifiedOpaqueGatewayReady = ready;
          _verificationFailed = false;
        });
      }
      if (!ready && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text(_legacyRecreateMessage),
            backgroundColor: SupabaseColors.warning,
          ),
        );
      }
      return ready;
    } catch (_) {
      if (mounted) {
        setState(() {
          _verifiedOpaqueGatewayReady = false;
          _verificationFailed = true;
        });
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text(_unverifiedRecreateMessage),
            backgroundColor: SupabaseColors.warning,
          ),
        );
      }
      return false;
    } finally {
      if (mounted) setState(() => _verifyingGateway = false);
    }
  }

  void _doRecreate() async {
    if (!await _ensureOpaqueGatewayReady() || !mounted) return;

    final confirm = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: SupabaseColors.bg200,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(8),
          side: const BorderSide(color: SupabaseColors.border),
        ),
        title: const Row(
          children: [
            Icon(Icons.refresh_rounded, color: SupabaseColors.warning),
            SizedBox(width: 8),
            Text(
              'Recriar todos os serviços?',
              style: TextStyle(color: SupabaseColors.textPrimary),
            ),
          ],
        ),
        content: const Text(
          'Os containers pertencentes ao projeto serão recriados. A configuração '
          'do tenant Storage será atualizada sem reiniciar o Storage compartilhado. '
          'O projeto terá indisponibilidade temporária.',
          style: TextStyle(color: SupabaseColors.textSecondary, fontSize: 13),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext, false),
            child: const Text('Cancelar'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(dialogContext, true),
            style: TextButton.styleFrom(
              foregroundColor: SupabaseColors.warning,
            ),
            child: const Text('Recriar'),
          ),
        ],
      ),
    );

    if (confirm != true || !mounted) return;

    if (!await _ensureOpaqueGatewayReady() || !mounted) return;

    final tracker = Session();
    if (tracker.isBusy(widget.projectRef)) return;

    tracker.setBusy(widget.projectRef, true);
    try {
      final allServices = [
        'auth',
        'rest',
        'storage',
        'nginx',
        'meta',
      ];
      final result = await ref
          .read(projectRepositoryProvider)
          .recreateServices(widget.projectRef, allServices);

      final job = result.job;
      if (job != null) {
        final waited = await ref.read(projectJobsProvider.notifier).waitFor(
              job,
              project: widget.projectRef,
              action: 'recreate_services',
            );
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text(
                waited.message ??
                    (waited.ok
                        ? 'Serviços recriados com sucesso'
                        : 'Falha ao recriar serviços'),
              ),
              backgroundColor:
                  waited.ok ? SupabaseColors.success : SupabaseColors.error,
            ),
          );
        }
      } else if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(result.message ?? 'Serviços recriados com sucesso'),
            backgroundColor: SupabaseColors.success,
          ),
        );
      }
      if (mounted) {
        ref.invalidate(projectStatusProvider(widget.projectRef));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Erro ao recriar: $e'),
            backgroundColor: SupabaseColors.error,
          ),
        );
      }
    } finally {
      tracker.setBusy(widget.projectRef, false);
    }
  }
}
