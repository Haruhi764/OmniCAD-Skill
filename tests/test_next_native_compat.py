"""Run the existing simulated native cases with targeted test_next_native* discovery.

Normal discovery already includes the originals. No CLI, registry inventory,
real worker, external files or application are required by this selection.
"""
from fnmatch import fnmatch
from pathlib import Path
import tempfile
from unittest import TestSuite
from unittest.mock import patch


class _LocalSuite(TestSuite):
    def run(self, result, debug=False):
        evidence = Path(".local/evidence/native").resolve()
        evidence.mkdir(parents=True, exist_ok=True)
        with patch.object(tempfile, "tempdir", str(evidence)):
            return super().run(result, debug)


def load_tests(loader, tests, pattern):
    if not pattern or fnmatch("test_rc3_lifecycle.py", pattern):
        return tests  # Already discovered by the full suite.
    names = [
        "test_rc2.PublicationTests",
        "test_rc2_product.EngineeringRegression",
        "test_rc3_lifecycle.Lifecycle",
        "test_rc3_connection.Connection.test_persistent_startup_busy_is_bounded_and_stays_classified",
        "test_rc3_connection.Connection.test_implicit_version_never_launches_with_multiple_installed",
        "test_rc3_connection.Connection.test_exact_registry_with_three_installed_releases",
        "test_rc3_connection.Connection.test_no_matching_install_or_wrong_executable_blocks",
        "test_rc3_connection.Connection.test_other_instance_or_disconnected_never_launches",
        "test_rc4.InstallationIdentity",
        "test_rc4.NativeDxf.test_native_worker_rejects_non_dwg_and_count_loss",
        "test_v12.CapabilityTests.test_native_binding_finds_exact_non_active_document",
        "test_v12.CapabilityTests.test_startup_identity_retries_busy_but_not_disconnect",
        "test_v121.ComVersionTests.test_registration_changes_between_rot_and_launch",
        "test_v121.ComVersionTests.test_rot_wrong_version_no_dispatch_or_circuit",
        "test_v121.ComVersionTests.test_existing_circuit_untouched",
        "test_v121.EditProxyTests",
        "test_v13.SaveProxyEvidence",
        "test_v13_text_edit.TextEditEvidence",
        "test_feedback_followup.Feedback.test_misdirected_registration_can_only_attach_verified_running_release",
        "test_feedback_followup.Feedback.test_busy_tab_before_target_does_not_hide_target",
        "test_feedback_followup.Feedback.test_plot_uses_current_engine_after_tab_activation",
        "test_feedback_followup.Feedback.test_ansi_arch_media_names_use_physical_size",
        "test_evolution.EvolutionTests.test_readiness_can_survive_multiple_busy_reads_without_reopening",
        "test_evolution.EvolutionTests.test_classification_survives_causal_context",
        "test_evolution.EvolutionTests.test_mleader_compares_all_branches_and_restores_even_on_mismatch",
        "test_fidelity.ObliquePreflightTests",
    ]
    return _LocalSuite(loader.loadTestsFromNames(names))
