from aiagent26.device import run_export


class Device:
    def __init__(self, missing=None, confirm=True):
        self.missing = missing
        self.confirm = confirm
        self.export_clicks = 0

    def tap(self, target):
        if target == self.missing:
            return False
        if target == "export":
            self.export_clicks += 1
        return True

    def fill(self, target, value):
        return target != self.missing

    def success(self):
        return self.confirm


def test_export_requires_all_fields_and_success_confirmation():
    d = Device()
    assert run_export(d, "test@example.com", "1234")["status"] == "submitted"
    assert d.export_clicks == 1


def test_missing_consent_does_not_submit():
    d = Device(missing="consent")
    assert run_export(d, "test@example.com", "1234")["status"] == "needs_action"
    assert d.export_clicks == 0


def test_missing_pin_after_request_is_uncertain_without_retry():
    d = Device(missing="pin")
    assert run_export(d, "test@example.com", "1234")["status"] == "uncertain"
    assert d.export_clicks == 1


def test_no_confirmation_does_not_claim_success():
    d = Device(confirm=False)
    assert run_export(d, "test@example.com", "1234")["status"] == "uncertain"
    assert d.export_clicks == 1
