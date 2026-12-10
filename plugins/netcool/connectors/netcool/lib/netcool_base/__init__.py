"""netcool_base: the Netcool/OMNIbus ObjectServer HTTP REST interface, as this plugin's tasks use it.

client   one GET to /objectserver/restapi/<database>/<table> through curl (recorded and replayed by rwtask)
util     pure helpers: ObjectServer SQL quoting, severity and type names, times, ExtendedAttr parsing
alerts   the compact alert, list-alerts and get-alert
check    the connector check: one zero-row read per table rule
explore  query-table: one allow-listed table read
events   the alert.changed and alert.escalated polls (StateChange watermark plus a small state)
"""
