# Yearn V3 Vault Monitor

Python monitoring tool to collect comprehensive information about Yearn V3 vaults.

## Features

- Vault accounting and liquidity metrics
- Protocol and vault fee configurations
- Strategy information and governance details
- Profit locking and reporting cadence
- Control plane and permissioning analysis

## Installation

### 1. Create a virtual environment

```bash
python -m venv venv
```

### 2. Activate the virtual environment

**Linux/macOS:**
```bash
source venv/bin/activate
```

**Windows:**
```bash
venv\Scripts\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

## Usage

### Command Line

```bash
python yearn_v3_risk_checker.py <VAULT_ADDRESS> [--rpc RPC_URL] [--user USER_ADDRESS]
```

Examples:

```bash
# Monitor a vault with default RPC
python yearn_v3_risk_checker.py 0x3Ed6aa32c930253fc990dE58fF882B9186cd0072

# With custom RPC
python yearn_v3_risk_checker.py 0x1234... --rpc https://ethereum.publicnode.com

# With user address for maxWithdraw probes
python yearn_v3_risk_checker.py 0x1234... --user 0xabcd...
```

### Python API

```python
from yearn_v3_risk_checker import YearnV3RiskChecker

# Initialize the checker
checker = YearnV3RiskChecker("https://ethereum.publicnode.com")

# Check a vault
report = checker.check_vault("0x1234567890123456789012345678901234567890")

# Print the report
checker.print_report(report)

# Access the data
print(f"Total Assets: {report.total_assets}")
print(f"Management fee: {report.management_fee_bps/100}%")
print(f"Strategy count: {report.strategy_count}")
```

## Example Output

```
Yearn V3 Vault Monitor - cap USDC (capUSDC)
Vault: 0x3Ed6aa32c930253fc990dE58fF882B9186cd0072
Asset: 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48
API Version: 3.0.4
Timestamp: 2026-01-04 12:34:34

=== ACCOUNTING ===
Total Assets: 320,162,174.4126
Total Idle: 0.0000
Total Debt: 320,162,174.4126
Idle Ratio: 0.00%
Price Per Share: 1.01720500

=== PROFIT LOCKING (VAULT) ===
Profit Max Unlock Time: 0s (0.0 days)
Full Profit Unlock Date: 0
Profit Unlocking Rate: 0
Unlocked Shares: 0
Last Profit-Lock Update (lastProfitUpdate): 1752139115
Days Since Profit-Lock Update: 178

=== REPORTING FRESHNESS (VAULT-RECOGNIZED) ===
Max days since any strategy report (vault.last_report): 0
Min days since any strategy report (vault.last_report): 0
Debt-weighted days since report (vault.last_report): 0.00

=== PROTOCOL FEES (FACTORY) ===
Vault Factory: 0x770D0d1Fb036483Ed4AbB6d53c1C88fb277D812F
Factory Shutdown: False
Factory Governance: 0xFEB4acf3df3cDEA7399794D0869ef76A6EfAff52
Factory Pending Governance: 0x0000000000000000000000000000000000000000
Global Protocol Fee: 0.00%
Global Protocol Fee Recipient: 0x8E8EE92Dc7A146982003Abad26e4bC4e98776F69
Use Custom Protocol Fee: False
Vault Protocol Fee: 0.00%
Vault Protocol Fee Recipient: 0x8E8EE92Dc7A146982003Abad26e4bC4e98776F69

=== FEES CONFIG (ACCOUNTANT) ===
Custom Config: False
Management Fee: 0.00%
Performance Fee: 0.00%
Max Fee: 100.00%
Max Gain: 200.00%
Max Loss: 0.01%
Refund Ratio: 0.00%
Accountant Balance: 0.0000

=== STRATEGIES ===
Strategy Count: 1
Queue Has Duplicates: False
Max Concentration: 100.00%

Strategy 1: 0x7D7F72d393F242DA6e22D3b970491C06742984Ff
  Current Debt: 320,162,174.4126
  Max Debt: 115,792,089,237,316,190,183,760,311,394,656,140,241,344,763,643,041,023,198,016,376,741,560,320.0000
  Concentration: 100.00%
  Vault Days Since Report (vault.last_report): 0
  Strategy Days Since Report (strategy.lastReport): 0
  Strategy Total Assets: 320,162,174.4126
  Debt vs Assets Delta: 0.0000
  Is Shutdown: False
  Management: 0xb8FC49402dF3ee4f8587268FB89fda4d621a8793 (contract)
  Keeper: 0xBF664De63168720b57f1c93581512E9580E3E6f8 (contract)
  Emergency Admin: 0xc1ab5a9593E6e1662A9a44F84Df4F31Fc8A76B52 (EOA)
  Performance Fee: 0.00%
  Profit Unlock Days: 0.0

=== GOVERNANCE / CONTROL ===
Role Manager: 0x2995401cB465F3fbAE64a2D2f78Dfa571F570D24
Accountant: 0xF3F88f33f5eCc4F701BB1aE299537A0a44af3190
Governance: 0xD8236031d8279d82E615aF2BFab5FC0127A329ab (contract)
Management: 0xc1ab5a9593E6e1662A9a44F84Df4F31Fc8A76B52 (EOA)
Keeper: 0x52605BbF54845f520a3E94792d019f62407db2f8
Fee Manager: 0xb8FC49402dF3ee4f8587268FB89fda4d621a8793 (contract)
Pending Governance: 0x0000000000000000000000000000000000000000
Open Roles Mask: 0
Has Permissionless Role: False

=== STRATEGY FUND FLOW ANALYSIS ===

Strategy 1: 0x7D7F72d393F242DA6e22D3b970491C06742984Ff
  Fund Flow: Strategy → Aave V3 Pool → Aave V3
  Idle Asset Balance: 0.0000
  Approvals Detected (1):
    → Aave V3 Pool: 115,792,089,237,316,190,183,760,311,394,656,140,241,344,763,643,041,023,198,016,376,741,560,320.0000 [UNLIMITED]
      Spender: 0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2
  Receipt Tokens Held (1):
    → aEthUSDC (Aave V3): 320,163,438.6911
      Token: 0x98C23E9d8f34FEFb1B7BD6a91B7FF122F4e16F5c
  Detected Protocols: Aave V3 Pool, Aave V3
```

## Information Collected

### Accounting
- Total assets, idle, and debt
- Idle ratio and price per share
- Profit unlocking configuration

### Protocol Fees (Factory)
- Global and vault-specific protocol fees
- Factory governance and shutdown status

### Vault Fees (Accountant)
- Management and performance fees
- Health check parameters (maxGain, maxLoss)
- Refund ratio and accountant balance

### Strategies
- Strategy queue and concentration
- Individual strategy accounting
- Strategy governance (management, keeper, emergency admin)
- Strategy-level performance fees
- Reporting cadence

### Governance & Control
- Role manager, accountant, governance addresses
- Contract vs EOA identification
- Pending governance transfers
- Permissioning surface (open roles)

## Data Format

- Values in BPS (basis points): 10000 = 100%, 100 = 1%
- All addresses are checksummed
- Amounts are formatted with decimal precision

## Notes

- This tool collects on-chain data for monitoring purposes
- Always verify information through multiple sources (Etherscan, Yearn UI, etc.)
- Data is collected using strict ABI mode
- Requires web3.py and a working Ethereum RPC endpoint
