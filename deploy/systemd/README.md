# Boot-time mastership check

Installs a timer that runs `hapid/master.py --once --ttl 420` three minutes
after boot and every five minutes thereafter. Observe only; it acquires the
witness lease first and stands by if another master holds it.

    sudo cp deploy/systemd/hapi-master.{service,timer} /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now hapi-master.timer

TTL must exceed the timer interval (420s vs 300s), or mastership lapses between
checks and two masters with timers would alternate depending on who woke up in
the gap. The lease then survives one missed cycle and expires after two.

`/etc/systemd/system/` is outside the three paths the coexistence law names
(/opt/hapi, /var/lib/hapi, /etc/hapi). This is a deliberate extension for HAPI's
own unit; nothing else in systemd is touched.

DO NOT install on aup2 yet. It can reach the witness but none of the nine
working nodes, so if it booted first it would take the lease, be unable to
observe anything, and block aup1. The fix is an eligibility check in master.py:
do not acquire unless you can actually do the job.
