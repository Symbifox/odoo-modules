# Timer: My devices bridge (`bf_timesheet_timer_devices`)

A bridge and nothing else. It adds the phones paired with the Symbifox Timer app
(`bf_timesheet_timer_mobile`) to the person's **My devices** page
(`bf_devices`), so that revoking a device lives in one place.

Without it the app pairs perfectly well, but its phone appears nowhere in the
device list: it cannot be revoked from the website, only logged out from the
phone. Two gestures that claim the same thing without doing the same thing are
a trap.

It installs itself as soon as both modules are present and does not exist
otherwise: neither `bf_timesheet_timer_mobile` nor `bf_devices` depends on the
other. It adds to what other bridges register (the NFC tags bridge, for one)
instead of replacing it, whatever the loading order.

## License

Business Source License 1.1, see [LICENSE](LICENSE).
