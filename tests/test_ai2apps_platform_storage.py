# SPDX-License-Identifier: Apache-2.0
"""Migration and lifecycle tests for the AI2Apps platform database."""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from ai2apps.config import PLATFORM_DATABASE_SCHEMA_VERSION, PlatformConfig
from ai2apps.core import AppInstanceMode, SessionRetention, SessionStatus
from ai2apps.identity import RequestPrincipal
from ai2apps.installation_security import (
    LocalInstanceAlreadyRunningError,
    LocalSecurityIdentityClaimError,
)
from ai2apps.platform_runtime import PlatformRuntime
from ai2apps.storage import (
    DatabaseCorruptionError,
    DatabaseDiagnostics,
    FutureSchemaError,
    PlatformDatabase,
)
from ai2apps.storage.migrations import MIGRATIONS, Migration, apply_migrations
from ai2apps.storage.repositories import AppRepository, SessionRepository


def test_database_bootstrap_creates_current_platform_schema(tmp_path):
    database_path = tmp_path / "platform" / "ai2apps-platform.sqlite3"
    database = PlatformDatabase(database_path)

    state = database.initialize()

    assert state.path == database_path.resolve()
    assert state.schema_version == PLATFORM_DATABASE_SCHEMA_VERSION
    assert state.journal_mode == "wal"
    with database.connect() as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        ledger = connection.execute(
            "SELECT version, name, applied_at FROM schema_migrations"
        ).fetchall()
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5_000
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == PLATFORM_DATABASE_SCHEMA_VERSION
        )

    assert tables == {
        "agent_budget_accounts",
        "agent_budget_grants",
        "agent_budget_members",
        "agent_execution_leases",
        "agent_model_charges",
        "avatar_assets",
        "avatar_live_sessions",
        "business_event_facts",
        "business_event_retention",
        "doc_studio_images",
        "doc_studio_import_items",
        "doc_studio_imports",
        "doc_studio_materials",
        "doc_studio_outputs",
        "doc_studio_packs",
        "doc_studio_projects",
        "doc_studio_translation_outputs",
        "doc_studio_translation_profiles",
        "doc_studio_translation_sources",
        "doc_studio_versions",
        "hook_action_steps",
        "hook_consumer_acks",
        "hook_deliveries",
        "hook_executions",
        "hook_local_notices",
        "hook_previews",
        "hook_reports",
        "hook_requests",
        "hook_root_claims",
        "hook_rule_revisions",
        "hook_rules",
        "hook_run_bindings",
        "hook_steps",
        "mail_accounts",
        "mail_analysis",
        "mail_classification_overrides",
        "mail_drafts",
        "mail_image_permissions",
        "mail_local_reads",
        "mail_local_replies",
        "mail_message_markers",
        "mail_messages",
        "mail_priority_dismissals",
        "mail_smart_folder_presets",
        "mail_smart_folders",
        "mail_smart_view_sender_blocks",
        "model_api_tasks",
        "model_node_challenges",
        "model_node_credentials",
        "model_node_grants",
        "model_node_tasks",
        "model_recovery_attempts",
        "model_recovery_calls",
        "package_hook_audit",
        "package_hook_detail_reads",
        "package_hook_grants",
        "package_hook_requests",
        "sticker_operations",
        "system_task_acceptances",
        "tool_risk_classifications",
        "tool_risk_preferences",
        "knowledge_record_groups",
        "knowledge_record_attachments",
        "knowledge_image_ocr",
        "knowledge_bucket_routing",
        "session_tool_approval_rules",
        "task_nodes",
        "system_tasks",
        "system_task_attempts",
        "system_task_schedules",
        "custom_search_sources",
        "notification_producer_outbox",
        "studio_background_jobs",
        "app_definitions",
        "app_instances",
        "chat_collections",
        "chat_thread_entries",
        "events",
        "message_parts",
        "messages",
        "schema_migrations",
        "sessions",
        "service_dependencies",
        "service_descriptors",
        "service_instances",
        "tool_descriptors",
        "tool_invocations",
        "agent_concurrency_groups",
        "agent_compile_generations",
        "agent_definitions",
        "agent_drafts",
        "agent_recipes",
        "agent_interactions",
        "agent_runs",
        "agent_step_evidence",
        "agent_workflows",
        "agent_schedules",
        "agent_schedule_dispatches",
        "agent_delegations",
        "agent_status_lines",
        "run_steps",
        "capability_policies",
        "grant_leases",
        "capability_decisions",
        "session_sandboxes",
        "resource_handles",
        "artifacts",
        "artifact_exports",
        "process_executions",
        "process_log_chunks",
        "host_broker_requests",
        "publisher_trust",
        "service_packages",
        "service_package_files",
        "package_attestations",
        "service_dependency_locks",
        "service_operations",
        "worker_operations",
        "worker_preferences",
        "service_logs",
        "managed_service_processes",
        "interactive_packages",
        "local_patches",
        "effective_definitions",
        "app_mounts",
        "app_state_snapshots",
        "interactive_operations",
        "safe_mode_state",
        "safe_mode_patch_states",
        "capability_requests",
        "coder_projects",
        "coder_threads",
        "document_blobs",
        "attachments",
        "document_blocks",
        "secret_records",
        "remote_client_devices",
        "installations",
        "installation_memberships",
        "local_login_sessions",
        "cloud_ai_requests",
        "capability_exports",
        "capability_share_grants",
        "capability_share_grant_exports",
        "capability_share_audit",
        "local_network_access",
        "upstream_gateways",
        "upstream_gateway_activity",
        "upstream_route_settings",
        "federation_pairing_attempts",
        "local_security_identity",
        "messager_conversations",
        "messager_messages",
        "messager_peer_handshake_replays",
        "readaloud_projects",
        "readaloud_voice_profiles",
        "readaloud_characters",
        "readaloud_segments",
        "readaloud_render_jobs",
        "readaloud_render_segments",
        "video_generation_tasks",
        "provisioning_sessions",
        "gallery_assets",
        "gallery_collections",
        "gallery_collection_items",
        "video_studio_drafts",
        "imagine_studio_results",
        "studio_drafts",
        "studio_runs",
        "studio_run_steps",
        "studio_artifacts",
        "gallery_asset_handles",
        "knowledge_spaces",
        "knowledge_items",
        "knowledge_representations",
        "knowledge_chunks",
        "knowledge_fts",
        "knowledge_fts_config",
        "knowledge_fts_content",
        "knowledge_fts_data",
        "knowledge_fts_docsize",
        "knowledge_fts_idx",
        "knowledge_source_facets",
        "knowledge_tags",
        "knowledge_item_tags",
        "knowledge_change_log",
        "knowledge_settings",
        "knowledge_buckets",
        "knowledge_bucket_items",
        "knowledge_assets",
        "knowledge_context_buckets",
        "knowledge_session_contexts",
        "knowledge_session_context_buckets",
        "knowledge_index_states",
        "knowledge_import_jobs",
        "knowledge_import_job_entries",
        "knowledge_tag_suggestions",
        "agent_app_dependencies",
        "agent_capability_health",
        "agent_repair_candidates",
        "agent_run_knowledge_exports",
        "agent_site_package_bindings",
        "agent_site_package_events",
        "agent_site_states",
        "browser_profiles",
        "model_share_device_preferences",
        "model_share_jobs",
        "model_share_model_preferences",
        "peer_replay_tokens",
        "peer_sessions",
        "registry_install_continuations",
        "coding_subagents",
        "agent_deferred_waits",
        "coding_model_reservations",
        "browser_task_settings",
        "browser_domains",
        "browser_tasks",
        "browser_action_executions",
        "browser_profile_bindings",
        "mobile_app_access",
        "visitor_spaces",
        "browser_task_programs",
    }
    assert [(row[0], row[1]) for row in ledger] == [
        (1, "platform_bootstrap"),
        (2, "apps_sessions_messages_events"),
        (3, "generic_session_classification"),
        (4, "temporary_session_retention"),
        (5, "singleton_chat_collection"),
        (6, "service_and_tool_registry"),
        (7, "asynchronous_agent_runtime"),
        (8, "capability_policy_and_grant_leases"),
        (9, "workspace_resources_and_artifacts"),
        (10, "sandboxed_process_service"),
        (11, "trusted_service_packages"),
        (12, "installable_agents_apps_and_local_patches"),
        (13, "app_mount_context"),
        (14, "unified_capability_requests"),
        (15, "durable_tool_invocations"),
        (16, "pausable_agent_runs"),
        (17, "agent_run_delegation"),
        (18, "coder_projects_and_threads"),
        (19, "durable_attachments_and_documents"),
        (20, "keychain_secret_metadata"),
        (21, "mobile_app_mounts"),
        (22, "remote_client_devices"),
        (23, "installation_member_identity"),
        (24, "user_owned_coder_projects"),
        (25, "cloud_ai_request_ownership"),
        (26, "local_client_session_scope"),
        (27, "local_capability_sharing"),
        (28, "core_controlled_lan_access"),
        (29, "upstream_ai_gateways"),
        (30, "upstream_gateway_activity"),
        (31, "share_grant_request_budget"),
        (32, "share_services_and_agents"),
        (33, "parent_local_routing"),
        (34, "cloud_relay_parent_transport"),
        (35, "local_security_instance_identity"),
        (36, "messager_local_conversations"),
        (37, "messager_image_attachments"),
        (38, "messager_peer_replay_protection"),
        (39, "readaloud_studio_projects"),
        (40, "durable_video_generation_tasks"),
        (41, "acpf_provisioning_sessions"),
        (42, "desktop_session_authority_epochs"),
        (43, "acpf_trusted_app_instance_and_request_identity"),
        (44, "gallery_assets_and_collections"),
        (45, "video_studio_acpf_drafts"),
        (46, "imagine_studio_durable_history"),
        (47, "readaloud_voice_reference_assets"),
        (48, "system_knowledge_core"),
        (49, "knowledge_buckets_assets_and_context"),
        (50, "knowledge_p0_context_and_index_state"),
        (51, "knowledge_p1_ask_ingestion_and_citations"),
        (52, "knowledge_recoverable_import_staging"),
        (53, "knowledge_import_job_controls"),
        (54, "knowledge_tag_suggestion_lifecycle"),
        (55, "worker_management_operations_and_preferences"),
        (56, "readaloud_durable_render_jobs"),
        (57, "worker_operation_cancellation"),
        (58, "browser_agent_builder_drafts"),
        (59, "universal_agent_workflows_schedules"),
        (60, "repair_legacy_agent_active_generation"),
        (61, "site_agents_and_temporary_recipes"),
        (62, "agent_packages_health_repair_and_site_state"),
        (63, "site_agent_discovery_and_version_governance"),
        (64, "repair_knowledge_fts_delete_triggers"),
        (65, "user_browser_profiles"),
        (66, "peer_core_and_model_share_ledgers"),
        (67, "model_share_provider_preferences"),
        (68, "durable_registry_install_continuations"),
        (69, "model_share_multimodal_pricing_projection"),
        (70, "studio_runs_artifacts_drafts_and_gallery_handles"),
        (71, "video_task_invocation_identity"),
        (72, "readaloud_project_mini_app_scope"),
        (73, "readaloud_training_materials"),
        (74, "readaloud_segment_soft_delete"),
        (75, "readaloud_dialogue_output"),
        (76, "readaloud_cast_role"),
        (77, "readaloud_project_asr"),
        (78, "coding_subagent_cooperation"),
        (79, "native_coding_executor_upgrade"),
        (80, "browser_app_workspace_tasks"),
        (81, "browser_domain_icons"),
        (82, "retain_browser_domains"),
        (83, "browser_domain_interaction_mode"),
        (84, "browser_background_actions"),
        (85, "mobile_app_access"),
        (86, "visitor_spaces"),
        (87, "shared_webagent_programs"),
        (88, "composite_task_tree"),
        (89, "webagent_execution_tree"),
        (90, "pause_waiting_browser_runs"),
        (91, "owner_custom_search_sources"),
        (92, "notification_producer_outbox"),
        (93, "studio_background_jobs"),
        (94, "system_task_service"),
        (95, "system_task_trigger_compatibility"),
        (96, "session_tool_approval_rules"),
        (97, "knowledge_image_ocr"),
        (98, "knowledge_auto_bucket"),
        (99, "knowledge_grouped_records"),
        (100, "knowledge_screenshot_overlap"),
        (101, "business_event_facts"),
        (102, "readonly_event_hooks"),
        (103, "hook_consumer_execution"),
        (104, "hook_effect_receipts_and_monitoring"),
        (105, "package_hook_user_consent"),
        (106, "unknown_tool_risk_reviews"),
        (107, "doc_studio_projects"),
        (108, "doc_studio_project_deletion"),
        (109, "mail_accounts_and_inbox"),
        (110, "mail_gmail_oauth"),
        (111, "mail_smart_folders"),
        (112, "mail_smart_folder_presets"),
        (113, "mail_local_reads"),
        (114, "mail_finance_preset"),
        (115, "mail_message_markers"),
        (116, "mail_image_permissions"),
        (117, "mail_local_replies"),
        (118, "mail_drafts"),
        (119, "doc_studio_translation"),
        (120, "doc_studio_translation_layout"),
        (121, "doc_studio_translation_source_retention"),
        (122, "mail_smart_folder_filters"),
        (123, "mail_smart_view_sender_blocks"),
        (124, "sticker_operation_receipts"),
        (125, "agent_task_tree_budgets"),
        (126, "model_recovery_attempt_journal"),
        (127, "model_service_async_tasks"),
        (128, "model_node_instance_grants"),
        (129, "avatar_assets_and_live_sessions"),
    ]
    assert all(row[2].endswith("Z") for row in ledger)


def test_database_bootstrap_is_idempotent(tmp_path):
    database = PlatformDatabase(tmp_path / "platform.sqlite3")
    database.initialize()
    with database.connect() as connection:
        first_rows = connection.execute(
            "SELECT version, applied_at FROM schema_migrations ORDER BY version"
        ).fetchall()

    database.initialize()

    with database.connect() as connection:
        rows = connection.execute(
            "SELECT version, applied_at FROM schema_migrations"
        ).fetchall()
    assert rows == first_rows


def test_v60_repairs_legacy_agent_active_generation_pointer(tmp_path):
    connection = sqlite3.connect(tmp_path / "legacy-agent.sqlite3")
    apply_migrations(connection, MIGRATIONS[:59])
    connection.execute(
        """
        INSERT INTO agent_drafts(
            id,owner_user_id,name,description,site_scope_json,source_json,
            status,active_generation_id,revision,created_at,updated_at
        ) VALUES ('adraft_legacy','user','Legacy','','[]','{}','editing',NULL,2,
                  '2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')
        """
    )
    connection.execute(
        """
        INSERT INTO agent_compile_generations(
            id,draft_id,source_revision,source_digest,compiler_version,
            policy_version,ir_json,report_json,status,created_at,activated_at
        ) VALUES ('agen_legacy','adraft_legacy',1,'sha256:test','compiler','policy',
                  '{}','{}','active','2026-01-01T00:00:00Z','2026-01-01T00:00:01Z')
        """
    )
    connection.commit()

    apply_migrations(connection)

    row = connection.execute(
        "SELECT status,active_generation_id FROM agent_drafts WHERE id='adraft_legacy'"
    ).fetchone()
    assert row == ("active", "agen_legacy")
    connection.close()


def test_v71_separates_video_task_owner_from_invocation_identity(tmp_path):
    connection = sqlite3.connect(tmp_path / "video-identity-upgrade.sqlite3")
    apply_migrations(connection, MIGRATIONS[:70])
    now = "2026-09-21T00:00:00.000000Z"
    cloud_user_id = "b8696bee-d730-46b6-848c-e41f1f96a0b4"
    connection.execute(
        """INSERT INTO video_generation_tasks(
        id,actor_id,model_id,model_revision,status,request_json,request_hash,
        progress_json,input_manifest_json,created_at,updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            "vgt_cloud",
            f"ai2apps-user:{cloud_user_id}",
            "example/video",
            "revision",
            "failed",
            "{}",
            "sha256:test",
            "{}",
            "[]",
            now,
            now,
        ),
    )
    connection.execute(
        """INSERT INTO video_generation_tasks(
        id,actor_id,model_id,model_revision,status,request_json,request_hash,
        progress_json,input_manifest_json,created_at,updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            "vgt_api",
            "local-api:0123456789abcdef01234567",
            "example/video",
            "revision",
            "failed",
            "{}",
            "sha256:test-api",
            "{}",
            "[]",
            now,
            now,
        ),
    )
    connection.commit()

    apply_migrations(connection)

    rows = connection.execute(
        "SELECT id,actor_id,invocation_actor_id FROM video_generation_tasks ORDER BY id"
    ).fetchall()
    connection.close()
    assert rows == [
        ("vgt_api", "local-api:0123456789abcdef01234567", "local"),
        ("vgt_cloud", cloud_user_id, cloud_user_id),
    ]


def test_schema_v55_adds_durable_worker_management_state(tmp_path):
    database_path = tmp_path / "worker-management-upgrade.sqlite3"
    connection = sqlite3.connect(database_path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    apply_migrations(connection, MIGRATIONS[:54])
    assert connection.execute(
        "SELECT name FROM sqlite_master WHERE name='worker_operations'"
    ).fetchone() is None

    apply_migrations(connection)

    tables = {
        row[0]
        for row in connection.execute(
            """SELECT name FROM sqlite_master WHERE type='table'
               AND name IN ('worker_operations','worker_preferences')"""
        )
    }
    indexes = {
        row[0]
        for row in connection.execute(
            """SELECT name FROM sqlite_master WHERE type='index'
               AND tbl_name='worker_operations'"""
        )
    }
    connection.close()
    assert tables == {"worker_operations", "worker_preferences"}
    assert "ux_worker_operations_idempotency" in indexes


def test_schema_v42_preserves_existing_local_session_authority(tmp_path):
    database_path = tmp_path / "session-authority-upgrade.sqlite3"
    connection = sqlite3.connect(database_path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    apply_migrations(connection, MIGRATIONS[:41])
    now = "2026-08-25T00:00:00.000000Z"
    connection.execute(
        """INSERT INTO installations(
        id,cloud_device_id,organization_id,organization_type,core_user_id,
        billing_account_id,access_epoch,status,created_at,updated_at
        ) VALUES ('installation','device','organization','household','owner',
                  'billing',7,'active',?,?)""",
        (now, now),
    )
    connection.execute(
        """INSERT INTO installation_memberships(
        installation_id,cloud_user_id,role,status,membership_epoch,
        last_verified_at,created_at,updated_at
        ) VALUES ('installation','owner','core','active',3,?,?,?)""",
        (now, now, now),
    )
    connection.execute(
        """INSERT INTO local_login_sessions(
        token_digest,installation_id,actor_user_id,role_snapshot,
        membership_epoch,created_at,expires_at,last_access_check_at,client_scope
        ) VALUES (?,'installation','owner','core',3,?,?,?,'desktop')""",
        ("d" * 64, now, "2027-02-21T00:00:00.000000Z", now),
    )

    apply_migrations(connection)

    row = connection.execute(
        """SELECT access_epoch,local_session_epoch,account_session_epoch
        FROM local_login_sessions WHERE token_digest=?""",
        ("d" * 64,),
    ).fetchone()
    connection.close()
    assert tuple(row) == (7, 1, 1)


def test_schema_v32_preserves_existing_capability_shares(tmp_path):
    database_path = tmp_path / "share-upgrade.sqlite3"
    connection = sqlite3.connect(database_path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    apply_migrations(connection, MIGRATIONS[:31])
    now = "2026-08-16T00:00:00.000000Z"
    export_id = "exp_" + "e" * 32
    grant_id = "shr_" + "g" * 32
    audit_id = "sha_" + "a" * 32
    connection.execute(
        """INSERT INTO capability_exports(
        id,kind,target_id,display_name,protocols_json,status,
        created_by_user_id,revision,created_at,updated_at
        ) VALUES (?,?,?,?,?,'active','owner',1,?,?)""",
        (export_id, "tool", "system.echo", "Echo", '["mcp"]', now, now),
    )
    connection.execute(
        """INSERT INTO capability_share_grants(
        id,label,token_digest,status,max_concurrency,created_by_user_id,
        request_count,created_at,updated_at,max_requests
        ) VALUES (?,? ,?,'active',1,'owner',1,?,?,10)""",
        (grant_id, "Existing", "d" * 64, now, now),
    )
    connection.execute(
        "INSERT INTO capability_share_grant_exports(grant_id,export_id) VALUES (?,?)",
        (grant_id, export_id),
    )
    connection.execute(
        """INSERT INTO capability_share_audit(
        id,grant_id,export_id,operation,status,duration_ms,created_at
        ) VALUES (?,?,?,'tool:system.echo','completed',1,?)""",
        (audit_id, grant_id, export_id, now),
    )
    connection.close()

    PlatformDatabase(database_path).initialize()

    with PlatformDatabase(database_path).connect() as upgraded:
        assert tuple(
            upgraded.execute(
                "SELECT kind,target_id FROM capability_exports WHERE id=?", (export_id,)
            ).fetchone()
        ) == ("tool", "system.echo")
        assert tuple(
            upgraded.execute(
                "SELECT grant_id,export_id FROM capability_share_grant_exports"
            ).fetchone()
        ) == (grant_id, export_id)
        assert (
            upgraded.execute("SELECT id FROM capability_share_audit").fetchone()[0]
            == audit_id
        )
        upgraded.execute(
            """INSERT INTO capability_exports(
            id,kind,target_id,display_name,protocols_json,status,
            created_by_user_id,revision,created_at,updated_at
            ) VALUES (?,?,?,?,?,'active','owner',1,?,?)""",
            (
                "exp_" + "n" * 32,
                "agent",
                "ai2apps.general-agent",
                "Agent",
                '["mcp"]',
                now,
                now,
            ),
        )


def test_schema_v1_upgrades_to_current_without_rewriting_ledger(tmp_path):
    database_path = tmp_path / "upgrade.sqlite3"
    connection = sqlite3.connect(database_path, isolation_level=None)
    apply_migrations(
        connection,
        (Migration(version=1, name="platform_bootstrap"),),
    )
    first_applied_at = connection.execute(
        "SELECT applied_at FROM schema_migrations WHERE version = 1"
    ).fetchone()[0]
    connection.close()

    state = PlatformDatabase(database_path).initialize()

    assert state.schema_version == PLATFORM_DATABASE_SCHEMA_VERSION
    with PlatformDatabase(database_path).connect() as connection:
        ledger = connection.execute(
            "SELECT version, name, applied_at FROM schema_migrations ORDER BY version"
        ).fetchall()
    assert ledger[0] == (1, "platform_bootstrap", first_applied_at)
    assert ledger[1][0:2] == (2, "apps_sessions_messages_events")
    assert ledger[2][0:2] == (3, "generic_session_classification")
    assert ledger[3][0:2] == (4, "temporary_session_retention")
    assert ledger[4][0:2] == (5, "singleton_chat_collection")
    assert ledger[5][0:2] == (6, "service_and_tool_registry")
    assert ledger[6][0:2] == (7, "asynchronous_agent_runtime")
    assert ledger[7][0:2] == (8, "capability_policy_and_grant_leases")
    assert ledger[8][0:2] == (9, "workspace_resources_and_artifacts")
    assert ledger[9][0:2] == (10, "sandboxed_process_service")
    assert ledger[10][0:2] == (11, "trusted_service_packages")
    assert ledger[11][0:2] == (12, "installable_agents_apps_and_local_patches")
    assert ledger[12][0:2] == (13, "app_mount_context")
    assert ledger[13][0:2] == (14, "unified_capability_requests")
    assert ledger[14][0:2] == (15, "durable_tool_invocations")
    assert ledger[15][0:2] == (16, "pausable_agent_runs")
    assert ledger[16][0:2] == (17, "agent_run_delegation")
    assert ledger[17][0:2] == (18, "coder_projects_and_threads")


def test_schema_v4_backfills_temporary_expiry_and_enforces_policy(tmp_path):
    database_path = tmp_path / "upgrade-v3.sqlite3"
    with sqlite3.connect(database_path, isolation_level=None) as connection:
        apply_migrations(connection, MIGRATIONS[:3])
        connection.execute("PRAGMA foreign_keys = ON")
        now = "2025-01-01T00:00:00.000000Z"
        app_id = "app_" + "1" * 32
        instance_id = "appi_" + "2" * 32
        session_id = "ses_" + "3" * 32
        connection.execute(
            """
            INSERT INTO app_definitions(
                id, package_id, package_version, display_name, instance_mode,
                source, created_at, updated_at
            ) VALUES (?, 'upgrade.test', '1.0.0', 'Upgrade', 'multiple',
                      'local', ?, ?)
            """,
            (app_id, now, now),
        )
        connection.execute(
            """
            INSERT INTO app_instances(
                id, app_definition_id, status, created_at, updated_at
            ) VALUES (?, ?, 'active', ?, ?)
            """,
            (instance_id, app_id, now, now),
        )
        connection.execute(
            """
            INSERT INTO sessions(
                id, app_instance_id, retention, created_at, updated_at
            ) VALUES (?, ?, 'temporary', ?, ?)
            """,
            (session_id, instance_id, now, now),
        )

    PlatformDatabase(database_path).initialize()

    with sqlite3.connect(database_path) as connection:
        expires_at = connection.execute(
            "SELECT expires_at FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()[0]
        assert expires_at == "2025-01-02T00:00:00.000000Z"
        with pytest.raises(sqlite3.IntegrityError, match="retention policy"):
            connection.execute(
                "UPDATE sessions SET expires_at = NULL WHERE id = ?", (session_id,)
            )


def test_concurrent_database_bootstrap_serializes_migrations(tmp_path):
    database_path = tmp_path / "platform.sqlite3"

    with ThreadPoolExecutor(max_workers=2) as executor:
        states = list(
            executor.map(
                lambda _: PlatformDatabase(database_path).initialize(),
                range(2),
            )
        )

    assert [state.schema_version for state in states] == [
        PLATFORM_DATABASE_SCHEMA_VERSION,
        PLATFORM_DATABASE_SCHEMA_VERSION,
    ]
    with PlatformDatabase(database_path).connect() as connection:
        assert (
            connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
            == PLATFORM_DATABASE_SCHEMA_VERSION
        )


def test_migration_failure_rolls_back_schema_and_version(tmp_path):
    database_path = tmp_path / "rollback.sqlite3"
    connection = sqlite3.connect(database_path, isolation_level=None)
    migrations = (
        Migration(
            version=1,
            name="broken",
            statements=(
                "CREATE TABLE should_rollback (id INTEGER PRIMARY KEY)",
                "THIS IS NOT SQL",
            ),
        ),
    )

    with pytest.raises(sqlite3.OperationalError):
        apply_migrations(connection, migrations)

    tables = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    assert tables == []
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
    connection.close()


def test_future_database_schema_is_rejected_without_downgrade(tmp_path):
    database_path = tmp_path / "future.sqlite3"
    future_version = PLATFORM_DATABASE_SCHEMA_VERSION + 1
    with sqlite3.connect(database_path) as connection:
        connection.execute(f"PRAGMA user_version = {future_version}")

    with pytest.raises(FutureSchemaError, match="newer than supported"):
        PlatformDatabase(database_path).initialize()

    with sqlite3.connect(database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == future_version
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'schema_migrations'"
            ).fetchone()
            is None
        )


def test_corrupt_database_reports_typed_diagnostic(tmp_path):
    database_path = tmp_path / "corrupt.sqlite3"
    database_path.write_bytes(b"not a sqlite database")

    with pytest.raises(DatabaseCorruptionError, match="could not be read safely"):
        PlatformDatabase(database_path).initialize()


def test_platform_runtime_reports_ready_database(tmp_path):
    config = PlatformConfig.from_base_path(tmp_path)
    runtime = PlatformRuntime(config)

    before = runtime.database_status
    after = runtime.start()

    assert before.status == "not_initialized"
    assert before.schema_version == 0
    assert after.status == "ready"
    assert after.schema_version == PLATFORM_DATABASE_SCHEMA_VERSION
    assert after.target_schema_version == PLATFORM_DATABASE_SCHEMA_VERSION
    assert after.journal_mode == "wal"


def test_platform_runtime_rejects_two_live_hosts_for_the_same_data_root(tmp_path):
    first = PlatformRuntime(PlatformConfig.from_base_path(tmp_path))
    second = PlatformRuntime(PlatformConfig.from_base_path(tmp_path))
    first.start()
    try:
        with pytest.raises(LocalInstanceAlreadyRunningError, match="already active"):
            second.start()
    finally:
        first.stop()

    second.start()
    second.stop()


def test_platform_runtime_releases_root_lease_after_late_startup_failure(tmp_path):
    failing = PlatformRuntime(PlatformConfig.from_base_path(tmp_path))
    with (
        patch(
            "ai2apps.platform_runtime.create_secret_backend",
            side_effect=RuntimeError("simulated secret claim collision"),
        ),
        pytest.raises(RuntimeError, match="claim collision"),
    ):
        failing.start()

    recovered = PlatformRuntime(PlatformConfig.from_base_path(tmp_path))
    recovered.start()
    recovered.stop()


def test_copied_data_root_cannot_reuse_local_security_identity(tmp_path):
    original_root = tmp_path / "original"
    copied_root = tmp_path / "copy"
    original = PlatformRuntime(PlatformConfig.from_base_path(original_root))
    original.start()
    original.stop()
    shutil.copytree(original_root, copied_root)

    copied = PlatformRuntime(PlatformConfig.from_base_path(copied_root))
    with pytest.raises(LocalSecurityIdentityClaimError, match="another data root"):
        copied.start()


@pytest.mark.asyncio
async def test_runtime_retention_task_expires_temporary_sessions(tmp_path):
    runtime = PlatformRuntime(PlatformConfig.from_base_path(tmp_path))
    runtime.start()
    assert runtime.database is not None
    assert runtime.events is not None
    apps = AppRepository(runtime.database, runtime.events)
    definition = apps.create_definition(
        package_id="retention.test",
        package_version="1.0.0",
        display_name="Retention",
        instance_mode=AppInstanceMode.MULTIPLE,
    )
    instance = apps.create_instance(app_definition_id=definition.id)
    sessions = SessionRepository(runtime.database, runtime.events)
    session = sessions.create(
        app_instance_id=instance.id,
        retention=SessionRetention.TEMPORARY,
        expires_at="2025-01-01T00:00:00.000000Z",
    )

    await runtime.start_background_tasks(retention_interval_seconds=0.01)
    for _ in range(100):
        if sessions.get(session.id).status is SessionStatus.DELETED:
            break
        await asyncio.sleep(0.01)
    await runtime.stop_background_tasks()

    assert sessions.get(session.id).status is SessionStatus.DELETED
    assert runtime.events.latest_for_subject(session.id).type == "session.expired"


def test_database_diagnostics_and_atomic_online_backup(tmp_path):
    database = PlatformDatabase(tmp_path / "live.sqlite3")
    database.initialize()
    with database.transaction(write=True) as connection:
        connection.execute("CREATE TABLE operator_test(value TEXT NOT NULL)")
        connection.execute("INSERT INTO operator_test VALUES ('before')")

    diagnostics = database.diagnose()
    backup_path = tmp_path / "backups" / "platform.sqlite3"
    backup = database.backup(backup_path)
    with database.transaction(write=True) as connection:
        connection.execute("INSERT INTO operator_test VALUES ('after')")

    assert isinstance(diagnostics, DatabaseDiagnostics)
    assert diagnostics.quick_check == "ok"
    assert diagnostics.foreign_key_violations == 0
    assert diagnostics.schema_version == PLATFORM_DATABASE_SCHEMA_VERSION
    assert diagnostics.page_count > 0
    assert backup.destination_path == backup_path.resolve()
    assert backup.quick_check == "ok"
    with sqlite3.connect(backup_path) as connection:
        assert connection.execute("SELECT value FROM operator_test").fetchall() == [
            ("before",)
        ]


def test_uncommitted_write_is_absent_after_connection_crash(tmp_path):
    database = PlatformDatabase(tmp_path / "crash.sqlite3")
    database.initialize()
    connection = database.connect()
    connection.execute("BEGIN IMMEDIATE")
    uncommitted_version = PLATFORM_DATABASE_SCHEMA_VERSION + 1
    connection.execute(
        "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?, 'lost', ?)",
        (uncommitted_version, "2025-01-01T00:00:00.000000Z"),
    )
    connection.close()

    with database.connect() as reopened:
        assert (
            reopened.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE version = ?",
                (uncommitted_version,),
            ).fetchone()[0]
            == 0
        )


def test_server_lifecycle_boundary_publishes_ready_health(tmp_path):
    from omlx.server import (
        ServerState,
        app,
        start_ai2apps_platform,
        stop_ai2apps_platform,
    )

    state = ServerState(global_settings=SimpleNamespace(base_path=tmp_path))
    with patch("omlx.server._server_state", state):
        start_ai2apps_platform()
        try:
            response = TestClient(app, base_url="http://127.0.0.1").get("/v1/platform/health")
        finally:
            stop_ai2apps_platform()

    assert response.status_code == 200
    assert response.json()["database"] == {
        "configured": True,
        "status": "ready",
        "schema_version": PLATFORM_DATABASE_SCHEMA_VERSION,
        "target_schema_version": PLATFORM_DATABASE_SCHEMA_VERSION,
        "filename": "ai2apps-platform.sqlite3",
        "journal_mode": "wal",
    }


def test_server_lifecycle_binds_existing_checkpoint_downloader(tmp_path):
    from omlx.server import (
        ServerState,
        start_ai2apps_platform,
        stop_ai2apps_platform,
    )

    downloader = SimpleNamespace(model_dir=tmp_path / "models")
    state = ServerState(
        global_settings=SimpleNamespace(base_path=tmp_path),
        hf_downloader=downloader,
    )
    with patch("omlx.server._server_state", state):
        runtime = start_ai2apps_platform()
        try:
            assert runtime.provisioning is not None
            assert runtime.provisioning.hf_downloader is downloader
            assert runtime.provisioning.model_installer is not None
        finally:
            stop_ai2apps_platform()


def test_fastapi_lifespan_starts_and_stops_platform_runtime(tmp_path):
    from omlx.server import ServerState, app, verify_ai2apps_platform_access
    from omlx.settings import GlobalSettings

    state = ServerState(global_settings=GlobalSettings(base_path=tmp_path))

    async def authorize_test_request(request: Request):
        request.state.ai2apps_principal = RequestPrincipal.legacy_local()
        return True

    with (
        patch("omlx.server._server_state", state),
        patch("omlx.utils.network.detect_server_aliases", return_value=[]),
        TestClient(app, base_url="http://127.0.0.1") as client,
    ):
        app.dependency_overrides[verify_ai2apps_platform_access] = (
            authorize_test_request
        )
        try:
            response = client.get("/v1/platform/health")
            services = client.get("/v1/platform/services")
            echo = client.post(
                "/v1/platform/tools/system.echo/invoke",
                json={"arguments": {"value": "lifespan-ready"}},
            )
            assert state.ai2apps_platform_runtime is not None
            assert response.json()["database"]["status"] == "ready"
            assert {item["service_key"] for item in services.json()["items"]} == {
                "ai2apps.diagnostics",
                "ai2apps.package-app-adapters",
                "ai2apps.package-mini-app-adapters",
                "ai2apps.builtin-app-adapters",
                "ai2apps.documents",
                "ai2apps.images",
                "ai2apps.knowledge-service",
                "ai2apps.mcp",
                "ai2apps.model-runtime",
                "ai2apps.process",
                "ai2apps.agent-runtime",
                "ai2apps.app-development",
                "ai2apps.browser",
                "ai2apps.terminal",
                "ai2apps.web-research",
                "ai2apps.workspace",
            }
            assert echo.json()["output"] == {"value": "lifespan-ready"}
        finally:
            app.dependency_overrides.pop(verify_ai2apps_platform_access, None)

    assert state.ai2apps_platform_runtime is None
