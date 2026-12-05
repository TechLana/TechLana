# Payments (backup): custodial USDC escrow on Solana devnet

A stand-in for the payments service that implements the agreed contract with **real devnet transactions**. The launcher uses it whenever there is no `payments/start.sh`.

| Endpoint | Does |
|---|---|
| `POST /tab/open {ceiling, purpose}` → `{tab_id, lock_tx}` | moves `ceiling` USDC payer → escrow |
| `POST /tab/settle {tab_id, actual_amount}` → `{settle_tx, refund_tx}` | moves `actual_amount` escrow → seller and the rest escrow → payer. On a full refund `settle_tx` is the refund transfer. Settling twice returns the first result. |
| `GET /tab/{tab_id}` | tab state |
| `GET /health` | wallets and live USDC balances |
| `POST /recycle` | **rehearsal helper:** sends everything the demo seller received back to the payer |

It is **custodial**: the service holds the escrow wallet's key. It is not an on-chain escrow program, so say "escrow wallet", not "smart contract", in the demo.

## Wallets (devnet)

| Role | Address | Keypair file (never commit) |
|---|---|---|
| Payer | `68pzub9tXVLgX8faLQTh6JGWx7q2yhoC26MFaTU9vhFL` | `~/.config/solana/techlana-wallet.json` |
| Escrow | `GcJtB8AEfnuQM5r69Z9MwBcxHJ8Gyr2bQrPAURVcSwCF` | `~/.config/solana/techlana-escrow.json` |
| Demo seller | `BjoyskCZZL99fMcV9di9fhc8imDUH35shCVNRrhYBiZN` | `~/.config/solana/techlana-seller.json` |

Every listing pays the same demo seller wallet; the listing's seller handle is for display.

## Run

```bash
./start.sh            # port 8002; needs the Solana CLI (spl-token) and the keypair files above
```

Config via env or `.env`: `PAYER_KEYPAIR`, `ESCROW_KEYPAIR`, `SELLER_KEYPAIR`, `USDC_MINT`, `SOLANA_RPC_URL`, `MAX_CEILING_USDC` (safety cap per tab, default 20). Tab state is kept in `tabs.json` so a restart doesn't lose open tabs.

Tested: contract check passes; on-chain balances match to the base unit (lock 0.05, settle 0.02, refund 0.03); full flow on devnet: refund of 13 USDC on a no-ship order, release of 14 USDC on a delivered one.
