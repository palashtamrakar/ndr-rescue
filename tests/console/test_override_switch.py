"""Overriding a STOP is off until a manager switches it on."""

ME = "human:Fatima"


def flip(who, allowed):
    return who.post("/override-switch", {"allowed": allowed})


def test_it_starts_off_so_a_stop_is_obeyed_at_once_in_a_persons_chat(ctx, make_chat, world, desk):
    cid = make_chat(ctx)
    desk.take(cid)
    ctx.chat.handle_customer_message(cid, "stop")
    view = desk.view(cid)
    assert view["stop"] is None and view["chat"]["opted_out"] and view["chat"]["opted_out_by"] == "customer"
    assert desk.post(f"/conversations/{cid}/stop-override").status_code == 409
    assert desk.say(cid, "are you sure?").status_code == 409
    assert world.sql("SELECT 1 FROM stop_override") == []


def test_only_a_manager_can_switch_it_and_each_change_is_kept(desk, boss, world):
    assert flip(desk, True).status_code == 403
    assert boss.get("/overrides").json()["switch"] == {
        "allowed": False,
        "changed_by": None,
        "changed_at": None,
    }
    for allowed in (True, True, False):  # the second click changes nothing
        assert flip(boss, allowed).json()["allowed"] is allowed
    assert boss.get("/overrides").json()["switch"]["changed_by"] == "Ritu"
    rows = world.sql("SELECT allowed, changed_by FROM override_switch ORDER BY id")
    assert [(r["allowed"], r["changed_by"]) for r in rows] == [(True, "human:Ritu"), (False, "human:Ritu")]


def test_switched_on_the_popup_asks_and_an_override_works(ctx, make_chat, world, desk, boss):
    flip(boss, True)
    cid = make_chat(ctx)
    desk.take(cid)
    world.stop(cid)
    assert desk.view(cid)["stop"]["can_override"]
    assert desk.post(f"/conversations/{cid}/stop-override").status_code == 200
    assert desk.say(cid, "Did you mean stop the delivery?").status_code == 200


def test_switched_off_while_the_popup_is_open_nobody_can_override(ctx, make_chat, world, desk, boss):
    flip(boss, True)
    cid = make_chat(ctx)
    desk.take(cid)
    world.stop(cid)
    flip(boss, False)
    assert not desk.view(cid)["stop"]["can_override"]
    assert desk.post(f"/conversations/{cid}/stop-override").status_code == 409
    assert not ctx.chat.override_stop(cid, ME)  # the shared code refuses as well, not only the page


def test_switched_off_later_the_old_override_no_longer_counts(ctx, make_chat, world, desk, boss):
    flip(boss, True)
    cid = make_chat(ctx)
    desk.take(cid)
    world.stop(cid)
    desk.post(f"/conversations/{cid}/stop-override")
    flip(boss, False)
    assert desk.say(cid, "hello?").status_code == 409
    assert "switched off" in desk.view(cid)["reply_locked"]
    desk.chat(cid, "close")
    assert desk.view(cid)["chat"]["opted_out"]
