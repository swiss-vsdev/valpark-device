#!/usr/bin/env bash
# 4G prioritaire, WiFi en repli. Lancé par valpark-4g.service au boot.
set -u

export PYTHONPATH=/opt/valpark
VENV=/opt/valpark/.venv/bin/python

wait_for_usb() {
    for _ in $(seq 1 60); do
        ip link show usb0 >/dev/null 2>&1 && return 0
        sleep 2
    done
    return 1
}

bring_up() {
    wait_for_usb || return 1
    "$VENV" /opt/valpark/scripts/modem_setup.py || true
    ip link set usb0 up 2>/dev/null || true
    dhclient -v usb0 >/dev/null 2>&1 || true

    for _ in $(seq 1 30); do
        ip -4 -o addr show dev usb0 2>/dev/null | grep -q 'inet ' && break
        sleep 1
    done

    # Le DHCP du modem donne une IP mais pas toujours de route par défaut.
    usb_ip=$(ip -4 -o addr show dev usb0 2>/dev/null | awk '{print $4}' | cut -d/ -f1)
    if [ -n "$usb_ip" ]; then
        usb_gw=$(echo "$usb_ip" | awk -F. '{print $1 "." $2 "." $3 ".1"}')
        ip route replace default via "$usb_gw" dev usb0 metric 0 2>/dev/null || true
    fi

    # Le WiFi garde sa route mais avec une métrique plus élevée : la 4G gagne.
    wifi_gw=$(ip route 2>/dev/null | awk '$1 == "default" && $4 == "wlan0" {print $3; exit}')
    if [ -z "$wifi_gw" ]; then
        wifi_ip=$(ip -4 -o addr show dev wlan0 2>/dev/null | awk '{print $4}' | cut -d/ -f1)
        [ -n "$wifi_ip" ] && wifi_gw=$(echo "$wifi_ip" | awk -F. '{print $1 "." $2 "." $3 ".1"}')
    fi
    if [ -n "$wifi_gw" ]; then
        ip route del default via "$wifi_gw" dev wlan0 2>/dev/null || true
        ip route replace default via "$wifi_gw" dev wlan0 metric 200 2>/dev/null || true
    fi
}

echo "[4g] initialisation"
bring_up

while true; do
    if ! curl -s -o /dev/null --max-time 8 --interface usb0 https://example.com; then
        sleep 5
        if ! curl -s -o /dev/null --max-time 8 --interface usb0 https://example.com; then
            echo "[4g] liaison perdue, repli WiFi puis nouvelle tentative"
            ip route del default dev usb0 2>/dev/null || true
            sleep 10
            bring_up
        fi
    fi
    sleep 30
done
