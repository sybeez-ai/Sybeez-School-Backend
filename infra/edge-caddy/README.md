# Sybeez School edge: Caddy + Redis on one t4g.nano (replaces ALB + ElastiCache)

Changed live on 2026-12-02 (account 213433448375, ap-south-1). Goal: cut the monthly AWS bill
without downtime. Everything here was applied with the AWS CLI; this folder is the record.

## What runs where
| Piece | Resource |
|---|---|
| Edge instance | EC2 `sybeez-school-edge` i-0660ac359c12ecf72, t4g.nano, AL2023 arm64, subnet ap-south-1a, private IP 172.31.45.10 |
| Public IP | EIP `sybeez-school-edge-eip` 43.204.66.92 |
| Security group | `sybeez-school-edge-sg` sg-0a7355e02c02cfc4f: 80/443 from anywhere, 6379 only from `sybeez-school-app-sg` |
| App SG rule | `sybeez-school-app-sg` allows 8000-8001 from the edge SG (the ALB SG rule is still there) |
| IAM | role `sybeez-school-edge-role` / profile `sybeez-school-edge-profile`: SSM core, Route 53 `_acme-challenge` records only, read `/sybeez-school/edge/*` |
| Service discovery | Cloud Map private DNS `school.internal` (ns-gvion7assjetvkwp): `api.school.internal` (8000), `ai.school.internal` (8001), registered by the ECS services |
| TLS | Let's Encrypt via Route 53 DNS-01 (Caddy `caddy-dns/route53` module), auto-renewed |
| Redis | `redis6` on the edge instance, password in SSM SecureString `/sybeez-school/edge/redis-password`; the app reads `REDIS_URL` from Secrets Manager `sybeez-school/redis` (AWSPREVIOUS = old ElastiCache URL) |
| DNS | `api.school.sybeez.ai` and `ai.school.sybeez.ai`: A 43.204.66.92, TTL 60 (were ALB aliases) |
| Wake page | Lambda `sybeez-school-idle-wake-page` function URL; Caddy forwards to it whenever no task answers (asleep or starting) |
| Idle controller | `EDGE_MODE=caddy`: no ALB rule toggling, API health = GET https://api.school.sybeez.ai/health; KVS flag cached in SSM `/sybeez-school/idle-shutdown/cf-flag` |

Files: `Caddyfile` (deployed to /etc/caddy/Caddyfile), `user-data.sh` (bootstrap; the launcher
substitutes `__WAKE_URL__` and appends the Caddyfile). Manage the box with SSM Run Command or
Session Manager (no SSH key, no port 22).

## Rollback (ALB path), in order
1. DNS: UPSERT `api.school.sybeez.ai` and `ai.school.sybeez.ai` back to alias records for the ALB
   (only possible while the ALB exists; otherwise recreate the ALB first, see the git history of
   the AI repo `.github/scripts/reconcile_ai_edge.py`).
2. ECS: `update-service --load-balancers` with the target groups (api 8000 -> sybeez-school-api-tg,
   ai 8001 -> sybeez-school-ai-tg).
3. Controller: remove `EDGE_MODE` (defaults to `alb`) or publish version 1 (pre-change code).
4. Redis: restore ElastiCache from the final snapshot `sybeez-school-cache-final-20261202`, then
   `secretsmanager update-secret-version-stage` to move AWSCURRENT back, and force-redeploy api + worker.
