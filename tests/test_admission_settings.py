"""Queue timeout configuration boundaries."""

import pytest

from quality_gate.environments import admission
from quality_gate.environments.admission import AdmissionConfigurationError

DEFAULT_QUEUE_WAIT_SECONDS = 120
MAX_QUEUE_WAIT_SECONDS = 240


@pytest.mark.parametrize("raw", ["-1", "241", "abc", "1.5", " 10", "1000"])
def test_invalid_queue_wait_settings_are_rejected(raw: str) -> None:
	with pytest.raises(AdmissionConfigurationError):
		admission.queue_timeout_seconds({admission.QUEUE_TIMEOUT_ENV: raw})


def test_queue_wait_setting_has_bounded_default_and_zero_wait_option() -> None:
	assert admission.queue_timeout_seconds({}) == DEFAULT_QUEUE_WAIT_SECONDS
	assert admission.queue_timeout_seconds({admission.QUEUE_TIMEOUT_ENV: "0"}) == 0
	assert (
		admission.queue_timeout_seconds({admission.QUEUE_TIMEOUT_ENV: str(MAX_QUEUE_WAIT_SECONDS)})
		== MAX_QUEUE_WAIT_SECONDS
	)
