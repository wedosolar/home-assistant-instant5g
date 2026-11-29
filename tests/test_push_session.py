"""Subscription state machine (no I/O): subscribe, renew, loss, recovery, restarts, duplicates."""

from __future__ import annotations

from dataclasses import replace

from custom_components.instant5g.push import (
    RENEW_S,
    RESEND_S,
    RESENDS,
    RETRY_S,
    SILENCE_S,
    PushSession,
    Reason,
    Report,
    Verdict,
)

BOOT = 0xA1B2C3D4


def report(seq: int, reason: Reason = Reason.HEARTBEAT, boot_id: int = BOOT, uptime: int = 100):
    return Report(
        reason=reason,
        seq=seq,
        boot_id=boot_id,
        uptime_s=uptime,
        power_w=10.0,
        pv1_w=5.0,
        pv2_w=5.0,
        pv1_v=30.0,
        pv2_v=30.0,
        pv1_a=0.2,
        pv2_a=0.2,
        energy_kwh=100.0,
        state=3,
        fault=0,
        inv_version=514,
        stale=False,
        flashing=False,
    )


def answer(seq: int, **kw: int) -> Report:
    return report(seq, Reason.SUBSCRIBED, **kw)


def subscribed(now: float = 0.0) -> PushSession:
    """A session whose first subscribe at `now` was answered at once."""
    session = PushSession(now)
    assert session.poll(now).send
    assert session.receive(answer(0), now) is Verdict.ACCEPTED
    return session


def test_subscribes_at_start_then_waits() -> None:
    session = PushSession(0.0)
    assert not session.healthy
    assert session.poll(0.0).send
    assert not session.poll(1.0).send
    assert session.next_wakeup(1.0) == RESEND_S


def test_timing_constants() -> None:
    # Renewals keep a host firewall's UDP flow open (Linux: 120 s for a replied flow).
    assert RENEW_S == 90
    assert RETRY_S == 300  # while push is lost (e.g. at night)
    assert SILENCE_S == 330
    assert (RESEND_S, RESENDS) == (3, 3)


def test_answer_makes_it_healthy_and_renews_every_90_s() -> None:
    session = subscribed()
    assert session.healthy
    assert not session.poll(RENEW_S - 1).send
    assert session.next_wakeup(10.0) == RENEW_S
    assert session.poll(RENEW_S).send


def test_unanswered_subscribe_is_resent_3_times_then_lost() -> None:
    session = subscribed()
    sends = [t for t in range(90, 102) if session.poll(float(t)).send]
    assert sends == [90, 93, 96, 99]
    # The renewal stays unanswered: lost at the end of the last wait.
    step = session.poll(102)
    assert step.lost
    assert not session.healthy
    assert session.losses == 1
    # Then keep trying every 5 min from the start of the failed round.
    assert not session.poll(389).send
    assert session.poll(390).send


def test_answer_to_a_resend_counts() -> None:
    session = subscribed()
    assert session.poll(90).send
    assert session.poll(93).send
    assert session.receive(answer(1), 94) is Verdict.ACCEPTED
    assert not session.poll(110).lost
    assert session.healthy
    # The next renewal is due RENEW_S after the answer.
    assert not session.poll(183).send
    assert session.poll(184).send


def test_silence_is_loss() -> None:
    # With 90 s renewals an unanswered renewal is normally noticed first; silence still
    # counts on its own (here no poll ran in between).
    session = subscribed()
    assert not session.poll(SILENCE_S).lost
    assert session.poll(SILENCE_S + 1).lost
    assert not session.healthy
    # Reported once only.
    assert not session.poll(200 + SILENCE_S + 2).lost
    assert session.losses == 1


def test_wakeup_covers_silence_deadline() -> None:
    session = subscribed()
    session.receive(report(1), 50.0)
    # Renewal (90) comes before the silence deadline (381): the earlier one wins.
    assert session.next_wakeup(50.0) == RENEW_S
    session.poll(RENEW_S)
    assert session.next_wakeup(RENEW_S) == RENEW_S + RESEND_S


def test_recovery_after_loss() -> None:
    session = subscribed()
    session.poll(400.0)  # silence since 0 -> lost
    assert not session.healthy
    assert session.receive(report(2), 401.0) is Verdict.ACCEPTED
    assert session.healthy
    assert session.losses == 1


def test_duplicate_and_reordered_reports_are_dropped() -> None:
    session = subscribed()
    assert session.receive(report(5), 10.0) is Verdict.ACCEPTED
    assert session.receive(report(5), 11.0) is Verdict.DUPLICATE
    assert session.receive(report(4), 12.0) is Verdict.DUPLICATE
    assert session.receive(report(7), 13.0) is Verdict.ACCEPTED  # gaps are normal


def test_seq_wraps() -> None:
    session = PushSession(0.0)
    session.poll(0.0)
    session.receive(answer(0xFFFF), 0.0)
    assert session.receive(report(0), 1.0) is Verdict.ACCEPTED


def test_new_boot_id_is_a_restart_and_resubscribes_at_once() -> None:
    session = subscribed()
    session.receive(report(9), 10.0)
    # A big-change report from a new boot (not an answer): the subscription is gone.
    assert session.receive(report(0, Reason.CHANGE, boot_id=0x1234), 20.0) is Verdict.RESTARTED
    assert session.poll(20.0).send
    # Its seq is the new reference: 0 again is a duplicate, 1 is new.
    assert session.receive(report(0, boot_id=0x1234), 21.0) is Verdict.DUPLICATE


def test_new_boot_answering_our_subscribe_needs_no_resubscribe() -> None:
    # Dawn: the device rebooted; our subscribe is answered by the new boot.
    session = subscribed()
    session.poll(400.0)  # lost overnight
    assert session.poll(600.0).send
    assert session.receive(answer(0, boot_id=0x5555), 601.0) is Verdict.RESTARTED
    assert session.healthy
    assert not session.poll(602.0).send
    # The next renewal: RENEW_S after the answer.
    assert not session.poll(690.0).send
    assert session.poll(691.0).send


def test_uptime_going_back_with_same_boot_id_is_a_restart() -> None:
    session = subscribed()
    session.receive(report(9, uptime=1000), 10.0)
    assert session.receive(report(10, uptime=5), 20.0) is Verdict.RESTARTED


def test_request_now_subscribes_at_once_only_when_not_healthy() -> None:
    session = subscribed()
    session.request_now(10.0)
    assert not session.poll(10.0).send  # healthy: keep the renewal schedule
    session.poll(400.0)  # lost
    session.poll(600.0)  # retry round starts ...
    for t in (603, 606, 609, 612):
        session.poll(float(t))  # ... and fails
    assert not session.poll(650.0).send
    session.request_now(651.0)
    assert session.poll(651.0).send


def test_first_subscribe_unanswered_is_not_counted_as_loss() -> None:
    session = PushSession(0.0)
    for t in (0, 3, 6, 9):
        assert session.poll(float(t)).send
    step = session.poll(12.0)
    assert not step.lost  # it was never healthy
    assert session.losses == 0
    assert session.poll(300.0).send


def test_state_for_diagnostics() -> None:
    session = subscribed(5.0)
    session.receive(replace(report(3), seq=3), 50.0)
    info = session.as_dict(80.0)
    assert info == {
        "subscribed": True,
        "last_report_age_s": 30.0,
        "losses": 0,
        "boot_id": f"{BOOT:08x}",
        "seq": 3,
    }
