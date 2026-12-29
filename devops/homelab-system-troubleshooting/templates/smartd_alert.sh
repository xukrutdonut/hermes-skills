#!/bin/bash
# smartd_alert.sh - Script de alerta para smartd
# smartd llama a este script via -M exec cuando detecta un problema SMART
# Registra la alerta en el journal y envia notificacion

logger -t smartd-alert "SMART ALERT: $(date '+%Y-%m-%d %H:%M:%S') $SMARTD_DEVICESTRING"
logger -t smartd-alert "  Message: $SMARTD_MESSAGE"
logger -t smartd-alert "  Full: $SMARTD_FULLMESSAGE"

# Si hay mail configurado, descomentar:
# echo "$SMARTD_FULLMESSAGE" | mail -s "SMART Alert: $SMARTD_DEVICESTRING" root