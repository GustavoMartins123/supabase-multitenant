import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:seletor_de_projetos/data/project_repository.dart';
import 'package:seletor_de_projetos/services/project_service.dart';
import 'package:seletor_de_projetos/services/step_up_authentication_service.dart';
import 'package:seletor_de_projetos/providers/project_jobs_provider.dart';
import 'package:seletor_de_projetos/session.dart';
import 'package:seletor_de_projetos/supabase_colors.dart';
import 'package:web/web.dart' as web;
import 'dialogs/transfer_project_dialog.dart';
import 'models/all_users.dart';
import 'models/project_info.dart';
import 'models/project_docker_status.dart';
import 'widgets/error_box.dart';

class UserProjectsAdminScreen extends ConsumerStatefulWidget {
  final String userIdHash;
  final String userName;

  const UserProjectsAdminScreen({
    super.key,
    required this.userIdHash,
    required this.userName,
  });

  @override
  ConsumerState<UserProjectsAdminScreen> createState() =>
      _UserProjectsAdminScreenState();
}

class _UserProjectsAdminScreenState
    extends ConsumerState<UserProjectsAdminScreen>
    with SingleTickerProviderStateMixin {
  List<ProjectInfo> _projects = [];
  final Map<String, ProjectDockerStatus> _liveStatuses = {};
  int _loadGeneration = 0;
  bool _loading = true;
  String? _loadError;
  String? _serverDomain;
  final Session _session = Session();
  late AnimationController _fadeController;
  late Animation<double> _fadeAnimation;

  @override
  void initState() {
    super.initState();
    _session.busyListenable.addListener(_onBusyChanged);
    _fetchProjects();
    _fetchConfig();

    _fadeController = AnimationController(
      duration: const Duration(milliseconds: 400),
      vsync: this,
    );
    _fadeAnimation = CurvedAnimation(
      parent: _fadeController,
      curve: Curves.easeOut,
    );
    _fadeController.forward();
  }

  @override
  void dispose() {
    _session.busyListenable.removeListener(_onBusyChanged);
    _fadeController.dispose();
    super.dispose();
  }

  void _onBusyChanged() {
    if (!mounted) return;
    _safeSetState(() {});
  }

  void _safeSetState(VoidCallback fn) {
    if (mounted) setState(fn);
  }

  Future<void> _fetchConfig() async {
    try {
      final data = await ref.read(projectRepositoryProvider).fetchConfig();
      final domain = data['server_domain'];
      _safeSetState(
        () => _serverDomain =
            domain is String && domain.isNotEmpty ? domain : null,
      );
    } catch (_) {
      _safeSetState(() => _serverDomain = null);
    }
  }

  Future<List<AvailableUser>> _loadAvailableUsers(String projectName) async {
    try {
      final repository = ref.read(projectRepositoryProvider);
      final data = await repository.getTransferAvailableUsers(
        projectName,
        mode: 'admin',
      );

      return data
          .map((item) => AvailableUser.fromJson(item))
          .where((user) => user.isActive == true)
          .toList();
    } catch (e) {
      throw Exception('Erro ao carregar usuários disponíveis: $e');
    }
  }

  Future<void> _transferProject(String projectName, String newOwnerId) async {
    await ref
        .read(projectRepositoryProvider)
        .transferProject(projectName, newOwnerId);
    _showSnack(
      'Projeto "$projectName" transferido!',
      SupabaseColors.success,
    );
    await _fetchProjects();
  }

  void _showTransferDialog(String projectName) {
    showDialog(
      context: context,
      builder: (context) => TransferProjectDialog(
        projectName: projectName,
        onTransfer: (newOwnerId) => _transferProject(projectName, newOwnerId),
        loadAvailableUsers: _loadAvailableUsers,
      ),
    );
  }

  Future<void> _fetchProjects() async {
    final generation = ++_loadGeneration;
    _safeSetState(() {
      _loading = true;
      _loadError = null;
    });
    try {
      final projects = await ref
          .read(projectRepositoryProvider)
          .fetchAdminProjectsInfo(widget.userIdHash);
      if (!mounted || generation != _loadGeneration) return;
      final parsed = projects.map(ProjectInfo.fromJson).toList();
      final validRefs = parsed.map((p) => p.publicRef).toSet();
      _safeSetState(() {
        _projects = parsed;
        _liveStatuses.removeWhere((ref, _) => !validRefs.contains(ref));
      });
      unawaited(_refreshProjectStatuses(parsed, generation));
    } catch (error) {
      if (!mounted || generation != _loadGeneration) return;
      _safeSetState(() => _loadError = error.toString());
    } finally {
      if (mounted && generation == _loadGeneration) {
        _safeSetState(() => _loading = false);
      }
    }
  }

  Future<void> _refreshProjectStatuses(
    List<ProjectInfo> projects,
    int generation,
  ) async {
    final repository = ref.read(projectRepositoryProvider);
    final pending = projects.where((p) => !_session.isBusy(p.publicRef));
    await Future.wait(
      pending.map((project) async {
        try {
          final data = await repository.getFullStatus(project.publicRef);
          if (!mounted || generation != _loadGeneration) return;
          if (data is Map) {
            final status = ProjectDockerStatus.fromJson(
              Map<String, dynamic>.from(data),
            );
            _safeSetState(() => _liveStatuses[project.publicRef] = status);
          }
        } catch (_) {
          // Keep the status returned by projects-info if a single poll fails.
        }
      }),
    );
  }

  void _showSnack(String message, Color color) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(message, style: const TextStyle(color: Colors.white)),
        backgroundColor: color,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
        margin: const EdgeInsets.all(16),
      ),
    );
  }

  String? _getProjectUrl(String projectName) {
    final domain = _serverDomain;
    if (domain == null || domain.isEmpty) {
      return null;
    }
    return '$domain/$projectName';
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(projectJobsProvider, (previous, next) {
      final previousJobs = previous?.value ?? const [];
      final nextIds = next.value?.map((job) => job.id).toSet() ?? {};
      final relevantJobFinished = previousJobs.any(
        (job) =>
            !nextIds.contains(job.id) &&
            _projects.any((project) => project.projectUuid == job.projectUuid),
      );
      if (relevantJobFinished) _fetchProjects();
    });

    return Scaffold(
      backgroundColor: SupabaseColors.bg100,
      body: CustomScrollView(
        slivers: [
          SliverAppBar(
            floating: true,
            pinned: true,
            expandedHeight: 100,
            backgroundColor: SupabaseColors.bg100,
            surfaceTintColor: Colors.transparent,
            elevation: 0,
            leading: IconButton(
              icon: const Icon(
                Icons.arrow_back_rounded,
                color: SupabaseColors.textSecondary,
              ),
              onPressed: () => Navigator.of(context).pop(),
            ),
            flexibleSpace: FlexibleSpaceBar(
              titlePadding: const EdgeInsets.only(left: 56, bottom: 16),
              title: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    'Projetos',
                    style: TextStyle(
                      fontSize: 20,
                      fontWeight: FontWeight.w600,
                      color: SupabaseColors.textPrimary,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Row(
                    children: [
                      Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 6,
                          vertical: 2,
                        ),
                        decoration: BoxDecoration(
                          color: SupabaseColors.brand.withValues(alpha: 0.15),
                          borderRadius: BorderRadius.circular(4),
                        ),
                        child: Text(
                          widget.userName,
                          style: const TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.w600,
                            color: SupabaseColors.brand,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Text(
                        '• ${_projects.length} ${_projects.length == 1 ? 'projeto' : 'projetos'}',
                        style: const TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.normal,
                          color: SupabaseColors.textMuted,
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          SliverToBoxAdapter(
            child: FadeTransition(
              opacity: _fadeAnimation,
              child: _buildContent(context),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildContent(BuildContext context) {
    if (_loading) {
      return const Padding(
        padding: EdgeInsets.all(80),
        child: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              SizedBox(
                width: 32,
                height: 32,
                child: CircularProgressIndicator(
                  strokeWidth: 2,
                  color: SupabaseColors.brand,
                ),
              ),
              SizedBox(height: 16),
              Text(
                'Carregando projetos...',
                style: TextStyle(color: SupabaseColors.textMuted, fontSize: 13),
              ),
            ],
          ),
        ),
      );
    }

    if (_loadError != null) {
      return Padding(
        padding: const EdgeInsets.all(24),
        child: ErrorBox(
          message: _loadError!,
          onRetry: _fetchProjects,
        ),
      );
    }

    if (_projects.isEmpty) {
      return Padding(
        padding: const EdgeInsets.all(80),
        child: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: 80,
                height: 80,
                decoration: BoxDecoration(
                  color: SupabaseColors.surface200,
                  borderRadius: BorderRadius.circular(16),
                ),
                child: const Icon(
                  Icons.folder_open_rounded,
                  size: 36,
                  color: SupabaseColors.textMuted,
                ),
              ),
              const SizedBox(height: 20),
              const Text(
                'Nenhum projeto encontrado',
                style: TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w600,
                  color: SupabaseColors.textPrimary,
                ),
              ),
              const SizedBox(height: 8),
              const Text(
                'Este usuário ainda não possui projetos',
                style: TextStyle(fontSize: 13, color: SupabaseColors.textMuted),
              ),
            ],
          ),
        ),
      );
    }

    return Padding(
      padding: const EdgeInsets.all(24),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 1000),
          child: Column(
            children: _projects.map((p) => _buildProjectCard(p)).toList(),
          ),
        ),
      ),
    );
  }

  Widget _buildProjectCard(ProjectInfo project) {
    final activeJob = ref.watch(activeProjectJobProvider(project.publicRef));
    final busy = _session.isBusy(project.publicRef) || activeJob != null;
    final projectUrl = _getProjectUrl(project.publicRef);
    final liveStatus = _liveStatuses[project.publicRef];
    final effectiveStatus = liveStatus?.status ?? project.status;
    final running = liveStatus?.running ?? project.runningContainers;
    final total = liveStatus?.total ?? project.totalContainers;
    final isRunning = effectiveStatus == 'running';

    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      decoration: BoxDecoration(
        color: SupabaseColors.surface100,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(
          color: isRunning
              ? SupabaseColors.success.withValues(alpha: 0.3)
              : SupabaseColors.warning.withValues(alpha: 0.3),
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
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
                        : SupabaseColors.warning,
                    boxShadow: [
                      BoxShadow(
                        color: (isRunning
                                ? SupabaseColors.success
                                : SupabaseColors.warning)
                            .withValues(alpha: 0.5),
                        blurRadius: 6,
                        spreadRadius: 1,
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
                        project.displayName,
                        style: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                          color: SupabaseColors.textPrimary,
                        ),
                      ),
                      const SizedBox(height: 4),
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              projectUrl ?? 'URL do servidor indisponível',
                              style: const TextStyle(
                                fontSize: 11,
                                fontFamily: 'monospace',
                                color: SupabaseColors.textMuted,
                              ),
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                          const SizedBox(width: 4),
                          _MiniIconBtn(
                            icon: Icons.link_rounded,
                            tooltip: projectUrl == null
                                ? 'URL indisponível'
                                : 'Copiar URL',
                            onPressed: projectUrl == null
                                ? null
                                : () {
                                    Clipboard.setData(
                                      ClipboardData(text: projectUrl),
                                    );
                                    _showSnack(
                                      'URL copiada!',
                                      SupabaseColors.success,
                                    );
                                  },
                          ),
                        ],
                      ),
                      const SizedBox(height: 6),
                      Row(
                        children: [
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 6,
                              vertical: 2,
                            ),
                            decoration: BoxDecoration(
                              color: isRunning
                                  ? SupabaseColors.success.withValues(
                                      alpha: 0.15,
                                    )
                                  : SupabaseColors.warning.withValues(
                                      alpha: 0.15,
                                    ),
                              borderRadius: BorderRadius.circular(4),
                            ),
                            child: Text(
                              effectiveStatus.toUpperCase(),
                              style: TextStyle(
                                fontSize: 9,
                                fontWeight: FontWeight.w600,
                                letterSpacing: 0.5,
                                color: isRunning
                                    ? SupabaseColors.success
                                    : SupabaseColors.warning,
                              ),
                            ),
                          ),
                          const SizedBox(width: 8),
                          Text(
                            '$running/$total containers',
                            style: const TextStyle(
                              fontSize: 11,
                              color: SupabaseColors.textMuted,
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
                if (busy)
                  Container(
                    padding: const EdgeInsets.all(8),
                    decoration: BoxDecoration(
                      color: SupabaseColors.brand.withValues(alpha: 0.15),
                      borderRadius: BorderRadius.circular(6),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: SupabaseColors.brand,
                          ),
                        ),
                        if (activeJob?.progress != null) ...[
                          const SizedBox(width: 8),
                          Text(
                            '${activeJob!.progress}%',
                            style: const TextStyle(
                              color: SupabaseColors.brand,
                              fontSize: 11,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 12),
            const Divider(color: SupabaseColors.border, height: 1),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: _buildActionButton(
                    icon: Icons.open_in_new_rounded,
                    label: 'Abrir',
                    color: SupabaseColors.brand,
                    onPressed:
                        busy ? null : () => _openProject(project.publicRef),
                  ),
                ),
                const SizedBox(width: 6),
                Expanded(
                  child: _buildActionButton(
                    icon: Icons.play_arrow_rounded,
                    label: 'Start',
                    color: SupabaseColors.success,
                    onPressed: busy
                        ? null
                        : () => _doAction(project.publicRef, 'start'),
                  ),
                ),
                const SizedBox(width: 6),
                Expanded(
                  child: _buildActionButton(
                    icon: Icons.stop_rounded,
                    label: 'Stop',
                    color: SupabaseColors.error,
                    onPressed: busy
                        ? null
                        : () => _doAction(project.publicRef, 'stop'),
                  ),
                ),
                const SizedBox(width: 6),
                Expanded(
                  child: _buildActionButton(
                    icon: Icons.restart_alt_rounded,
                    label: 'Restart',
                    color: SupabaseColors.info,
                    onPressed: busy
                        ? null
                        : () => _doAction(project.publicRef, 'restart'),
                  ),
                ),
                const SizedBox(width: 6),
                Expanded(
                  child: _buildActionButton(
                    icon: Icons.swap_horiz_rounded,
                    label: 'Transferir',
                    color: Colors.purple,
                    onPressed: busy
                        ? null
                        : () => _showTransferDialog(project.publicRef),
                  ),
                ),
                const SizedBox(width: 6),
                Expanded(
                  child: _buildActionButton(
                    icon: Icons.delete_outline_rounded,
                    label: 'Excluir',
                    color: SupabaseColors.error,
                    onPressed: busy
                        ? null
                        : () => _confirmAndDelete(project.publicRef),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildActionButton({
    required IconData icon,
    required String label,
    required Color color,
    required VoidCallback? onPressed,
  }) {
    return Material(
      color: Colors.transparent,
      child: InkWell(
        onTap: onPressed,
        borderRadius: BorderRadius.circular(6),
        child: Container(
          padding: const EdgeInsets.symmetric(vertical: 8),
          decoration: BoxDecoration(
            color: onPressed == null
                ? SupabaseColors.bg300
                : color.withValues(alpha: 0.15),
            borderRadius: BorderRadius.circular(6),
            border: Border.all(
              color: onPressed == null
                  ? SupabaseColors.border
                  : color.withValues(alpha: 0.3),
            ),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(
                icon,
                color: onPressed == null ? SupabaseColors.textMuted : color,
                size: 16,
              ),
              const SizedBox(height: 2),
              Text(
                label,
                style: TextStyle(
                  fontSize: 9,
                  fontWeight: FontWeight.w500,
                  color: onPressed == null ? SupabaseColors.textMuted : color,
                ),
                textAlign: TextAlign.center,
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _openProject(String ref) {
    web.window.open(
      '${web.window.location.origin}/project/$ref',
      '_blank',
      'noopener,noreferrer',
    );
  }

  void _doAction(String projectName, String action) async {
    _session.setBusy(projectName, true);
    try {
      final result = await ref
          .read(projectRepositoryProvider)
          .doAction(projectName, action);

      final job = result.job;
      if (job != null) {
        final waited = await ref.read(projectJobsProvider.notifier).waitFor(
              job,
              project: projectName,
              action: action,
            );
        _showSnack(
          waited.message ??
              (waited.ok
                  ? 'Ação "$action" executada em "$projectName"'
                  : 'Falha ao executar "$action" em "$projectName"'),
          waited.ok ? SupabaseColors.success : SupabaseColors.error,
        );
      } else {
        _showSnack(
          result.message ?? 'Ação "$action" executada em "$projectName"',
          SupabaseColors.success,
        );
      }
    } catch (e) {
      _showSnack(e.toString(), SupabaseColors.error);
    } finally {
      _liveStatuses.remove(projectName);
      _session.setBusy(projectName, false);
      if (mounted) await _fetchProjects();
    }
  }

  void _confirmAndDelete(String projectName) async {
    bool sucesso = await ProjectService.confirmAndDeleteProject(
      context,
      projectName,
      requestStepUpToken:
          ref.read(stepUpAuthenticationServiceProvider).requestToken,
      submittedJobWaiter: (job) =>
          ref.read(projectJobsProvider.notifier).waitFor(
                job,
                project: projectName,
                action: 'delete',
                timeout: const Duration(minutes: 20),
              ),
    );

    if (sucesso) {
      _safeSetState(() {
        _projects.removeWhere((project) => project.publicRef == projectName);
      });
    }
  }
}

class _MiniIconBtn extends StatelessWidget {
  const _MiniIconBtn({
    required this.icon,
    required this.tooltip,
    required this.onPressed,
  });

  final IconData icon;
  final String tooltip;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    return Tooltip(
      message: tooltip,
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          onTap: onPressed,
          borderRadius: BorderRadius.circular(4),
          child: Padding(
            padding: const EdgeInsets.all(4),
            child: Icon(icon, size: 14, color: SupabaseColors.textMuted),
          ),
        ),
      ),
    );
  }
}
