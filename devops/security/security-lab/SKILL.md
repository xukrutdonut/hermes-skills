---
name: security-lab
description: Gateway de las 21 skills de ciberseguridad del homelab (Linux, red, contenedores, TLS, IR). Usa cuando una tarea de seguridad no encaje en homelab-security-hardening o github-secret-audit.
---

# Security Lab — gateway

Índice de las skills de seguridad instaladas en `devops/security/`. Carga con `skill_view(name)` solo la que corresponda; no cargues todas.

| Skill | Cuándo |
|---|---|
| analyzing-linux-audit-logs-for-intrusion | auditd/ausearch: intrusiones, privesc, actividad sospechosa en hosts Linux |
| analyzing-linux-system-artifacts | servidor comprometido: auth logs, cron/systemd persistence, SSH keys, rootkits |
| analyzing-persistence-mechanisms-in-linux | cazar persistencia: crontab, systemd, LD_PRELOAD, .bashrc, authorized_keys |
| performing-privilege-escalation-on-linux | de usuario bajo a root: misconfiguraciones, servicios vulnerables, kernel exploits |
| analyzing-docker-container-forensics | contenedor Docker comprometido: imágenes, capas, volúmenes, logs, runtime |
| scanning-docker-images-with-trivy | escanear una imagen con Trivy: CVEs, secretos, misconfig, salida SARIF/SPDX |
| scanning-network-with-nmap-advanced | recon de red con NSE, evasion de firewall/IDS, fingerprints de SO |
| analyzing-network-traffic-with-wireshark | captura/pcap con wireshark/tshark: tráfico malicioso, diagnóstico de protocolo |
| analyzing-network-packets-with-scapy | packets a mano con scapy: SYN scans, pcap, tráfico anómalo |
| analyzing-dns-logs-for-exfiltration | logs DNS: túneles, DGA, C2 encubierto, entropía y volumen |
| analyzing-web-server-logs-for-intrusion | logs Apache/Nginx: SQLi, LFI, traversal, scanners, brute-force |
| performing-security-headers-audit | headers HTTP: CSP, HSTS, X-Frame-Options, cookies |
| performing-ssl-tls-security-assessment | evaluación TLS con sslyze: protocolos, cifrados, cadena, Heartbleed/ROBOT |
| performing-ssl-certificate-lifecycle-management | ciclo de certs: CSR, emisión ACME, renovación, revocación |
| securing-github-actions-workflows | endurecer workflows: pin a SHA,permisos mínimos, inyección en expresiones |
| testing-api-security-with-owasp-top-10 | APIs contra OWASP API Top 10 (2023) con Burp/Postman |
| testing-for-json-web-token-vulnerabilities | JWT: algorithm confusion, none, kid/jku, secret débil |
| performing-service-account-credential-rotation | rotación de credenciales de cuentas de servicio y secretos en vault |
| triaging-security-incident | triaje inicial NIST 800-61r3 / SANS PICERL: tipo, prioridad, enrutado |
| building-incident-response-playbook | playbooks de IR: procedimientos, árboles de decisión, RACI, SOAR |
| validating-backup-integrity-for-recovery | integridad de backups: hashes, restore tests, corrupción, aire remoto |

Complementarias ya existentes: `homelab-security-hardening` (postura global), `github-secret-audit` (secretos en repos).