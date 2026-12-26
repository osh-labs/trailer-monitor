# Sources

Retrieved 2026-12-25.

## Victron

- [Victron Orion XS datasheet](https://www.victronenergy.com/upload/documents/Datasheet-Orion-XS-DC-DC-battery-charger-EN.pdf): ratings, VE.Direct
- [Victron Orion-Tr Smart Isolated specifications](https://www.victronenergy.com/media/pg/Orion-Tr_Smart_DC-DC_Charger_-_Isolated/en/specifications.html): no VE.Direct port
- [Victron SmartShunt manual](https://www.victronenergy.com/media/pg/SmartShunt/en/index-en.html): VE.Direct, no relay output, SOC synchronization
- [VE.Direct Protocol 3.34](https://www.victronenergy.com/upload/documents/VE.Direct-Protocol-3.34.pdf): Text fields by device, 1 s interval, multiple blocks, `---` for unavailable values
- [Orion XS 12/12-50A manual](https://www.victronenergy.com/media/pg/Orion_XS_12-12-50A_DC-DC_battery_charger/en/operation,-configuration-and-monitoring.html): low-temperature cutoff needs shared battery temperature
- [SmartShunt manual, interfacing](https://www.victronenergy.com/media/pg/SmartShunt/en/interfacing.html): temperature sharing with the optional sensor
- [Orion XS HEX protocol](https://www.victronenergy.de/upload/documents/Orion-XS-HEX-protocol.pdf): registers, 1 minute timeout, memory warning; battery temperature not available, and its estimate is the charger temperature

## Renogy batteries

- [Renogy RBT100LFP12SH manual](https://www.mygenerator.com.au/assets/files/RBT100LFP12SH_Manual.pdf) and [Core Mini self-heating manual](https://eu.renogy.com/cdn/shop/files/12V_100Ah_Self-Heating_Mini_Battery_UM.pdf): BMS limits and heating; the installed model may differ
- Community work on Renogy pack RS485 data, unofficial: [renogy-smart-battery](https://github.com/Grmume/renogy-smart-battery), [ESPHome configuration](https://community.home-assistant.io/t/esphome-renogy-smart-battery-12v-100ah-configuration/580609)

## Controller and solar

- [M5Stack StamPLC product page](https://docs.m5stack.com/en/core/StamPLC): relay rating, temperature range, pin map, power draw
- [SRNE Modbus protocol 3.9](https://cdn.shopify.com/s/files/1/0219/0154/files/MODBUS_PROTOCOL-_3.9.pdf): serial settings and register map; applicability to the installed model unconfirmed

## Cloud and alerts

- [AWS Lightsail pricing](https://aws.amazon.com/lightsail/pricing): instance plan
- [Cloudflare plans](https://www.cloudflare.com/plans/sase-zero-trust.md) and [one-time PIN](https://developers.cloudflare.com/cloudflare-one/identity/one-time-pin/)
- [Pushover API](https://pushover.net/api), [receipts](https://pushover.net/api/receipts), and [pricing](https://pushover.net/pricing): emergency priority, retry limits, acknowledgement, quota, license. Retrieved 2026-12-25
- [Twilio toll-free registration change](https://www.twilio.com/en-us/changelog/business-registration-numbers-required-for-toll-free-messaging-p), [AT&T email-to-text shutdown](https://www.att.com/support/article/wireless/KM1061254/), [Verizon email-to-text shutdown](https://www.verizon.com/support/vtext-vzwpix-shutdown/): why text alerts were dropped. Retrieved 2026-12-25

## Blues Notecard and Notehub

Read for the compatibility check in TELEMETRY_PLAN.md, section 16. No Notecard is planned.

- [Low bandwidth design](https://dev.blues.io/notecard/notecard-walkthrough/low-bandwidth-design/): Note templates, field types, dropped empty values, 8 KB guidance
- [Note requests](https://dev.blues.io/api-reference/notecard-api/note-requests/latest/): `note.add` arguments, Notefile types
- [Essential requests](https://dev.blues.io/notecard/notecard-walkthrough/essential-requests/): 100 unsynced Notes without a template, 25 Notefiles
- [Hub requests](https://dev.blues.io/api-reference/notecard-api/hub-requests/latest/): sync modes
- [Inbound requests and shared data](https://dev.blues.io/notecard/notecard-walkthrough/inbound-requests-and-shared-data/): inbound Notefiles and delivery delay
- [Time and location requests](https://dev.blues.io/notecard/notecard-walkthrough/time-and-location-requests/): time comes from Notehub after a sync
- [Event API](https://dev.blues.io/api-reference/notehub-api/event-api/): event field names
- [Routing to MQTT](https://dev.blues.io/guides-and-tutorials/routing-data-to-cloud/mqtt/): route settings, QoS, Notefile filter
- [Blues pricing](https://blues.com/pricing/) and [2025 pricing update](https://blues.com/blog/pricing-updates-2025/): charge per event, included cellular data

## Project library

- [VE.Direct library](https://github.com/osh-labs/VE.Direct_mppt_arduino): v0.1.0 source review; SmartShunt and Orion XS extension in progress

The Renogy inverter manual could not be retrieved. Get it once the model is known.
