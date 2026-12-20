# Tests

For a longer simulated play session, run
`BUFF_STRESS_FRAMES=500000 BUFF_MENU_CHANGES=10000 BUFF_STRESS_CYCLES=100 python3 -m pytest tests/test_heavy_use.py`.
On PipeWire with WirePlumber's policy profile, run
`dbus-run-session -- python3 scripts/chat-smoke.py` to test two simulated
voice clients and game/chat balance on private virtual devices.

Run `python3 scripts/distro-smoke.py IMAGE ...` with cached Podman images to check
package staging offline. This does not exercise device access or a desktop session.

```sh
python3 -m pytest
```
