from tools.payment_api import mock_payment


def test_mock_payment_matches_assignment_contract(capsys):
    result = mock_payment("Widgets Inc.", 5000.0)
    captured = capsys.readouterr()
    assert result == {"status": "success"}
    assert captured.out.strip() == "Paid 5000.0 to Widgets Inc."
