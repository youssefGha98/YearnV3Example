"""
Yearn V3 Vault Monitor
Monitoring tool to collect comprehensive information about Yearn V3 Vaults.

Fixes vs previous version:
- lastProfitUpdate is now treated as "profit-lock timestamp" (not "report cadence").
- Adds vault-level report freshness metrics derived from vault.strategies(strategy).last_report:
    * max_days_since_strategy_report
    * weighted_days_since_strategy_report (debt-weighted)
    * min_days_since_strategy_report
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any
from datetime import datetime

from web3 import Web3
from web3.contract import Contract

from abis import (
    VAULT_ABI,
    ROLE_MANAGER_ABI,
    ACCOUNTANT_ABI,
    ERC20_ABI,
    VAULT_FACTORY_ABI,
    TOKENIZED_STRATEGY_ABI,
    APPROVAL_CHECK_ABI,
)

# -----------------------------
# Data models
# -----------------------------


@dataclass
class VaultRiskReport:
    # Identity
    vault_address: str
    asset_address: str
    vault_name: str
    vault_symbol: str
    api_version: str

    # Governance / control plane (RoleManager)
    role_manager: str
    accountant: str
    governance: str
    management: str
    keeper: str
    pending_governance: str
    fee_manager: str

    governance_is_contract: bool
    management_is_contract: bool
    fee_manager_is_contract: bool

    # Protocol fee surface (VaultFactory)
    vault_factory: str
    factory_shutdown: bool
    factory_governance: str
    factory_pending_governance: str
    protocol_fee_bps_global: int
    protocol_fee_recipient_global: str
    use_custom_protocol_fee: bool
    protocol_fee_bps_for_vault: int
    protocol_fee_recipient_for_vault: str

    # Accountant config & fees
    management_fee_bps: int
    performance_fee_bps: int
    refund_ratio_bps: int
    max_fee_bps: int
    max_gain_bps: int
    max_loss_bps: int
    config_is_custom: bool

    # Liquidity / accounting state
    total_assets: int
    total_idle: int
    total_debt: int
    idle_ratio_bps: int
    decimals: int
    price_per_share: int

    # Profit locking state (Vault)
    last_profit_update: int
    profit_max_unlock_time: int
    full_profit_unlock_date: int
    unlocked_shares: int
    profit_unlocking_rate: int
    days_since_last_profit_lock_update: int

    # Reporting freshness (derived from vault.strategy.last_report, not profit-lock)
    max_days_since_strategy_report: int
    min_days_since_strategy_report: int
    weighted_days_since_strategy_report: float

    # Permissionless surface
    open_roles_mask: int
    has_any_permissionless_role: bool

    # Strategies (Vault queue + TokenizedStrategy reads)
    default_queue: List[str]
    queue_has_duplicates: bool
    strategy_count: int
    strategies: List[Dict[str, Any]]
    max_concentration_bps: int

    # Accountant asset balance (refund capacity)
    accountant_balance: int

    # Strategy underlying fund flow analysis
    strategy_fund_flows: List[Dict[str, Any]] = field(default_factory=list)


# -----------------------------
# Checker
# -----------------------------


class YearnV3RiskChecker:
    """
    Monitoring tool for Yearn V3 vaults (strict ABI mode).
    Collects comprehensive vault information for analysis.
    """

    VAULT_FACTORY_BY_VERSION = {
        "3.0.4": "0x770D0d1Fb036483Ed4AbB6d53c1C88fb277D812F",
    }

    def __init__(self, rpc_url: str):
        self.w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 30}))
        _ = self.w3.eth.block_number

    # ---------- helpers ----------

    def _cs(self, addr: str) -> str:
        return Web3.to_checksum_address(addr)

    def is_contract(self, address: str) -> bool:
        code = self.w3.eth.get_code(self._cs(address))
        return len(code) > 2

    def _format_amount(self, amount: int, decimals: int) -> str:
        return f"{amount / (10**decimals):,.4f}"

    def _now_ts(self) -> int:
        return int(self.w3.eth.get_block("latest")["timestamp"])

    def _days_ago(self, then_ts: int, now_ts: int) -> int:
        if then_ts <= 0:
            return 0
        if now_ts < then_ts:
            return 0
        return (now_ts - then_ts) // 86400

    def _analyze_strategy_fund_flow(
        self, strategy_addr: str, asset_addr: str, decimals: int
    ) -> Dict[str, Any]:
        """
        Analyze where a strategy's funds are deployed by checking:
        1. Token balances held by the strategy
        2. Approvals given by the strategy (indicates where funds can flow)
        3. Known protocol detection
        """
        strategy_addr = self._cs(strategy_addr)
        asset_addr = self._cs(asset_addr)

        result = {
            "strategy": strategy_addr,
            "asset": asset_addr,
            "idle_balance": 0,
            "approvals": [],
            "token_holdings": [],
            "detected_protocols": [],
            "fund_flow_summary": "Unknown",
        }

        # 1. Check idle asset balance in strategy
        try:
            asset_contract = self.w3.eth.contract(
                address=asset_addr, abi=APPROVAL_CHECK_ABI
            )
            idle_balance = asset_contract.functions.balanceOf(strategy_addr).call()
            result["idle_balance"] = int(idle_balance)
        except Exception as e:
            result["idle_balance_error"] = str(e)

        # 2. Known protocols to check for approvals (spenders that strategy may have approved)
        protocols_to_check = [
            # Aave V3
            ("0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2", "Aave V3 Pool"),
            # Compound V3 USDC
            ("0xc3d688B66703497DAA19211EEdff47f25384cdc3", "Compound V3 cUSDCv3"),
            # Yearn routers
            ("0x1112dbCF805682e828606f74AB717abf4b4FD8DE", "Yearn 4626 Router"),
            # Common DEXes
            ("0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D", "Uniswap V2 Router"),
            ("0xE592427A0AEce92De3Edee1F18E0157C05861564", "Uniswap V3 Router"),
            ("0xd9e1cE17f2641f24aE83637ab66a2cca9C378B9F", "SushiSwap Router"),
        ]

        for spender_addr, spender_name in protocols_to_check:
            try:
                allowance = asset_contract.functions.allowance(
                    strategy_addr, self._cs(spender_addr)
                ).call()
                if allowance > 0:
                    result["approvals"].append(
                        {
                            "spender": spender_addr,
                            "spender_name": spender_name,
                            "allowance": int(allowance),
                            "allowance_formatted": self._format_amount(
                                allowance, decimals
                            ),
                            "is_unlimited": allowance > 2**200,
                        }
                    )
                    result["detected_protocols"].append(spender_name)
            except Exception:
                pass  # Contract might not exist or not support allowance

        # 3. Check for receipt tokens (aTokens, cTokens, etc.) held by strategy
        receipt_tokens_to_check = [
            # Aave V3 aTokens (Ethereum)
            ("0x98C23E9d8f34FEFb1B7BD6a91B7FF122F4e16F5c", "aEthUSDC", "Aave V3"),
            # Compound V3
            ("0xc3d688B66703497DAA19211EEdff47f25384cdc3", "cUSDCv3", "Compound V3"),
        ]

        for token_addr, token_name, protocol_name in receipt_tokens_to_check:
            try:
                token_contract = self.w3.eth.contract(
                    address=self._cs(token_addr), abi=APPROVAL_CHECK_ABI
                )
                balance = token_contract.functions.balanceOf(strategy_addr).call()
                if balance > 0:
                    result["token_holdings"].append(
                        {
                            "token": token_addr,
                            "token_name": token_name,
                            "protocol": protocol_name,
                            "balance": int(balance),
                            "balance_formatted": self._format_amount(balance, decimals),
                        }
                    )
                    if protocol_name not in result["detected_protocols"]:
                        result["detected_protocols"].append(protocol_name)
            except Exception:
                pass

        # 4. Generate fund flow summary
        if result["detected_protocols"]:
            result["fund_flow_summary"] = " → ".join(
                ["Strategy"] + result["detected_protocols"]
            )
        elif result["idle_balance"] > 0:
            result["fund_flow_summary"] = "Funds held idle in strategy"
        else:
            result["fund_flow_summary"] = (
                "Unable to detect fund destination (may use custom protocol)"
            )

        return result

    # ---------- main ----------

    def check_vault(
        self, vault_address: str, user_address: Optional[str] = None
    ) -> VaultRiskReport:
        vault_addr = self._cs(vault_address)
        vault: Contract = self.w3.eth.contract(address=vault_addr, abi=VAULT_ABI)

        now_ts = self._now_ts()

        # 1) Identity
        asset_addr = vault.functions.asset().call()
        vault_name = vault.functions.name().call()
        vault_symbol = vault.functions.symbol().call()
        api_version = vault.functions.apiVersion().call()

        if api_version not in self.VAULT_FACTORY_BY_VERSION:
            raise ValueError(
                f"Unsupported apiVersion={api_version}. Add factory mapping in VAULT_FACTORY_BY_VERSION."
            )

        # 2) Core refs
        role_manager_addr = vault.functions.role_manager().call()
        accountant_addr = vault.functions.accountant().call()

        # 3) Governance plane (RoleManager)
        role_manager = self.w3.eth.contract(
            address=self._cs(role_manager_addr), abi=ROLE_MANAGER_ABI
        )
        governance = role_manager.functions.getGovernance().call()
        management = role_manager.functions.getManagement().call()
        keeper = role_manager.functions.getKeeper().call()
        pending_governance = role_manager.functions.getPendingGovernance().call()

        governance_is_contract = self.is_contract(governance)
        management_is_contract = self.is_contract(management)

        # 4) Accountant config & fees
        accountant = self.w3.eth.contract(
            address=self._cs(accountant_addr), abi=ACCOUNTANT_ABI
        )
        fee_config = accountant.functions.getVaultConfig(vault_addr).call()
        fee_manager = accountant.functions.feeManager().call()
        fee_manager_is_contract = self.is_contract(fee_manager)

        (
            management_fee,
            performance_fee,
            refund_ratio,
            max_fee,
            max_gain,
            max_loss,
            config_custom,
        ) = fee_config

        # accountant balance (refund capacity)
        asset_contract = self.w3.eth.contract(
            address=self._cs(asset_addr), abi=ERC20_ABI
        )
        accountant_balance = asset_contract.functions.balanceOf(
            self._cs(accountant_addr)
        ).call()

        # 5) Protocol fee surface (VaultFactory)
        factory_addr = self._cs(self.VAULT_FACTORY_BY_VERSION[api_version])
        factory = self.w3.eth.contract(address=factory_addr, abi=VAULT_FACTORY_ABI)

        factory_shutdown = factory.functions.shutdown().call()
        factory_governance = factory.functions.governance().call()
        factory_pending_governance = factory.functions.pendingGovernance().call()

        # Global protocol fee config
        (protocol_fee_bps_global, protocol_fee_recipient_global) = (
            factory.functions.protocol_fee_config().call()
        )

        # Per-vault protocol fee config
        use_custom_protocol_fee = factory.functions.use_custom_protocol_fee(
            vault_addr
        ).call()
        (protocol_fee_bps_for_vault, protocol_fee_recipient_for_vault) = (
            factory.functions.protocol_fee_config(vault_addr).call()
        )

        # 6) Liquidity / accounting
        total_assets = vault.functions.totalAssets().call()
        total_idle = vault.functions.totalIdle().call()
        total_debt = vault.functions.totalDebt().call()
        decimals = vault.functions.decimals().call()
        pps = vault.functions.pricePerShare().call()

        idle_ratio_bps = (
            (total_idle * 10_000 // total_assets) if total_assets > 0 else 0
        )

        # 7) Profit locking state (Vault) — renamed semantics
        last_profit_update = vault.functions.lastProfitUpdate().call()
        profit_max_unlock_time = vault.functions.profitMaxUnlockTime().call()
        full_profit_unlock_date = vault.functions.fullProfitUnlockDate().call()
        unlocked_shares = vault.functions.unlockedShares().call()
        profit_unlocking_rate = vault.functions.profitUnlockingRate().call()
        days_since_last_profit_lock_update = self._days_ago(last_profit_update, now_ts)

        # 8) Permissionless surface (roles for address(0))
        open_roles_mask = vault.functions.roles(
            self._cs("0x0000000000000000000000000000000000000000")
        ).call()
        has_any_permissionless_role = open_roles_mask != 0

        # 9) Strategies & queue (Vault + TokenizedStrategy)
        default_queue = vault.functions.get_default_queue().call()
        default_queue = [self._cs(a) for a in default_queue]
        queue_has_duplicates = len(default_queue) != len(set(default_queue))

        strategies: List[Dict[str, Any]] = []
        max_debt_seen = 0

        # Reporting freshness aggregates derived from vault-side last_report
        strat_days_list: List[int] = []
        debt_weighted_days_sum = 0.0
        debt_sum = 0.0

        for strategy_addr in default_queue:
            # Vault view of strategy params
            (activation, last_report_strat, current_debt, max_debt_for_strat) = (
                vault.functions.strategies(strategy_addr).call()
            )

            if current_debt > max_debt_seen:
                max_debt_seen = current_debt

            vault_days_since_report = self._days_ago(int(last_report_strat), now_ts)
            strat_days_list.append(vault_days_since_report)

            debt_sum += float(int(current_debt))
            debt_weighted_days_sum += float(int(current_debt)) * float(
                vault_days_since_report
            )

            # TokenizedStrategy view (accounting + control plane)
            strat = self.w3.eth.contract(
                address=strategy_addr, abi=TOKENIZED_STRATEGY_ABI
            )

            strat_is_shutdown = strat.functions.isShutdown().call()
            strat_management = strat.functions.management().call()
            strat_keeper = strat.functions.keeper().call()
            strat_emergency_admin = strat.functions.emergencyAdmin().call()
            strat_pending_management = strat.functions.pendingManagement().call()

            strat_perf_fee_bps = strat.functions.performanceFee().call()
            strat_perf_fee_recipient = strat.functions.performanceFeeRecipient().call()

            strat_total_assets = strat.functions.totalAssets().call()
            strat_last_report = strat.functions.lastReport().call()  # strategy-local
            strat_days_since_report = self._days_ago(int(strat_last_report), now_ts)

            strat_profit_max_unlock_time = strat.functions.profitMaxUnlockTime().call()
            strat_full_profit_unlock_date = (
                strat.functions.fullProfitUnlockDate().call()
            )
            strat_profit_unlocking_rate = strat.functions.profitUnlockingRate().call()
            strat_unlocked_shares = strat.functions.unlockedShares().call()

            debt_vs_assets_delta = int(strat_total_assets) - int(current_debt)

            strategies.append(
                {
                    "address": strategy_addr,
                    "activation": int(activation),
                    # Vault-recognized reporting timestamp (use this for vault reporting freshness)
                    "vault_last_report": int(last_report_strat),
                    "vault_days_since_report": int(vault_days_since_report),
                    "current_debt": int(current_debt),
                    "max_debt": int(max_debt_for_strat),
                    "concentration_bps": (
                        (int(current_debt) * 10_000 // int(total_debt))
                        if int(total_debt) > 0
                        else 0
                    ),
                    # Strategy-local state (informative, but not the same as vault-recognized report)
                    "strategy_last_report": int(strat_last_report),
                    "strategy_days_since_report": int(strat_days_since_report),
                    "strategy_is_shutdown": bool(strat_is_shutdown),
                    "strategy_management": strat_management,
                    "strategy_keeper": strat_keeper,
                    "strategy_emergency_admin": strat_emergency_admin,
                    "strategy_pending_management": strat_pending_management,
                    "strategy_management_is_contract": self.is_contract(
                        strat_management
                    ),
                    "strategy_keeper_is_contract": self.is_contract(strat_keeper),
                    "strategy_emergency_admin_is_contract": self.is_contract(
                        strat_emergency_admin
                    ),
                    "strategy_performance_fee_bps": int(strat_perf_fee_bps),
                    "strategy_performance_fee_recipient": strat_perf_fee_recipient,
                    "strategy_total_assets": int(strat_total_assets),
                    "debt_vs_strategy_assets_delta": int(debt_vs_assets_delta),
                    "strategy_profit_max_unlock_time": int(
                        strat_profit_max_unlock_time
                    ),
                    "strategy_full_profit_unlock_date": int(
                        strat_full_profit_unlock_date
                    ),
                    "strategy_profit_unlocking_rate": int(strat_profit_unlocking_rate),
                    "strategy_unlocked_shares": int(strat_unlocked_shares),
                }
            )

        max_concentration_bps = (
            (max_debt_seen * 10_000 // total_debt) if total_debt > 0 else 0
        )

        if strat_days_list:
            max_days_since_strategy_report = max(strat_days_list)
            min_days_since_strategy_report = min(strat_days_list)
            weighted_days_since_strategy_report = (
                (debt_weighted_days_sum / debt_sum)
                if debt_sum > 0
                else float(max_days_since_strategy_report)
            )
        else:
            max_days_since_strategy_report = 0
            min_days_since_strategy_report = 0
            weighted_days_since_strategy_report = 0.0

        # 10) Strategy fund flow analysis - check where each strategy deploys funds
        strategy_fund_flows: List[Dict[str, Any]] = []
        for strategy_addr in default_queue:
            fund_flow = self._analyze_strategy_fund_flow(
                strategy_addr, asset_addr, decimals
            )
            strategy_fund_flows.append(fund_flow)

        report = VaultRiskReport(
            vault_address=vault_address,
            asset_address=asset_addr,
            vault_name=vault_name,
            vault_symbol=vault_symbol,
            api_version=api_version,
            role_manager=role_manager_addr,
            accountant=accountant_addr,
            governance=governance,
            management=management,
            keeper=keeper,
            pending_governance=pending_governance,
            fee_manager=fee_manager,
            governance_is_contract=governance_is_contract,
            management_is_contract=management_is_contract,
            fee_manager_is_contract=fee_manager_is_contract,
            vault_factory=str(factory_addr),
            factory_shutdown=bool(factory_shutdown),
            factory_governance=str(factory_governance),
            factory_pending_governance=str(factory_pending_governance),
            protocol_fee_bps_global=int(protocol_fee_bps_global),
            protocol_fee_recipient_global=str(protocol_fee_recipient_global),
            use_custom_protocol_fee=bool(use_custom_protocol_fee),
            protocol_fee_bps_for_vault=int(protocol_fee_bps_for_vault),
            protocol_fee_recipient_for_vault=str(protocol_fee_recipient_for_vault),
            management_fee_bps=int(management_fee),
            performance_fee_bps=int(performance_fee),
            refund_ratio_bps=int(refund_ratio),
            max_fee_bps=int(max_fee),
            max_gain_bps=int(max_gain),
            max_loss_bps=int(max_loss),
            config_is_custom=bool(config_custom),
            total_assets=int(total_assets),
            total_idle=int(total_idle),
            total_debt=int(total_debt),
            idle_ratio_bps=int(idle_ratio_bps),
            decimals=int(decimals),
            price_per_share=int(pps),
            last_profit_update=int(last_profit_update),
            profit_max_unlock_time=int(profit_max_unlock_time),
            full_profit_unlock_date=int(full_profit_unlock_date),
            unlocked_shares=int(unlocked_shares),
            profit_unlocking_rate=int(profit_unlocking_rate),
            days_since_last_profit_lock_update=int(days_since_last_profit_lock_update),
            max_days_since_strategy_report=int(max_days_since_strategy_report),
            min_days_since_strategy_report=int(min_days_since_strategy_report),
            weighted_days_since_strategy_report=float(
                weighted_days_since_strategy_report
            ),
            open_roles_mask=int(open_roles_mask),
            has_any_permissionless_role=bool(has_any_permissionless_role),
            default_queue=default_queue,
            queue_has_duplicates=queue_has_duplicates,
            strategy_count=len(default_queue),
            strategies=strategies,
            max_concentration_bps=int(max_concentration_bps),
            accountant_balance=int(accountant_balance),
            strategy_fund_flows=strategy_fund_flows,
        )

        return report

    def print_report(self, report: VaultRiskReport):
        print(f"\nYearn V3 Vault Monitor - {report.vault_name} ({report.vault_symbol})")
        print(f"Vault: {report.vault_address}")
        print(f"Asset: {report.asset_address}")
        print(f"API Version: {report.api_version}")
        print(f"Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

        print("\n=== ACCOUNTING ===")
        print(
            f"Total Assets: {self._format_amount(report.total_assets, report.decimals)}"
        )
        print(f"Total Idle: {self._format_amount(report.total_idle, report.decimals)}")
        print(f"Total Debt: {self._format_amount(report.total_debt, report.decimals)}")
        print(f"Idle Ratio: {report.idle_ratio_bps / 100:.2f}%")
        print(f"Price Per Share: {report.price_per_share / (10**report.decimals):.8f}")

        print("\n=== PROFIT LOCKING (VAULT) ===")
        print(
            f"Profit Max Unlock Time: {report.profit_max_unlock_time}s ({report.profit_max_unlock_time / 86400:.1f} days)"
        )
        print(f"Full Profit Unlock Date: {report.full_profit_unlock_date}")
        print(f"Profit Unlocking Rate: {report.profit_unlocking_rate}")
        print(f"Unlocked Shares: {report.unlocked_shares}")
        print(
            f"Last Profit-Lock Update (lastProfitUpdate): {report.last_profit_update}"
        )
        print(
            f"Days Since Profit-Lock Update: {report.days_since_last_profit_lock_update}"
        )

        print("\n=== REPORTING FRESHNESS (VAULT-RECOGNIZED) ===")
        print(
            f"Max days since any strategy report (vault.last_report): {report.max_days_since_strategy_report}"
        )
        print(
            f"Min days since any strategy report (vault.last_report): {report.min_days_since_strategy_report}"
        )
        print(
            f"Debt-weighted days since report (vault.last_report): {report.weighted_days_since_strategy_report:.2f}"
        )

        print("\n=== PROTOCOL FEES (FACTORY) ===")
        print(f"Vault Factory: {report.vault_factory}")
        print(f"Factory Shutdown: {report.factory_shutdown}")
        print(f"Factory Governance: {report.factory_governance}")
        print(f"Factory Pending Governance: {report.factory_pending_governance}")
        print(f"Global Protocol Fee: {report.protocol_fee_bps_global / 100:.2f}%")
        print(f"Global Protocol Fee Recipient: {report.protocol_fee_recipient_global}")
        print(f"Use Custom Protocol Fee: {report.use_custom_protocol_fee}")
        print(f"Vault Protocol Fee: {report.protocol_fee_bps_for_vault / 100:.2f}%")
        print(
            f"Vault Protocol Fee Recipient: {report.protocol_fee_recipient_for_vault}"
        )

        print("\n=== FEES CONFIG (ACCOUNTANT) ===")
        print(f"Custom Config: {report.config_is_custom}")
        print(f"Management Fee: {report.management_fee_bps / 100:.2f}%")
        print(f"Performance Fee: {report.performance_fee_bps / 100:.2f}%")
        print(f"Max Fee: {report.max_fee_bps / 100:.2f}%")
        print(f"Max Gain: {report.max_gain_bps / 100:.2f}%")
        print(f"Max Loss: {report.max_loss_bps / 100:.2f}%")
        print(f"Refund Ratio: {report.refund_ratio_bps / 100:.2f}%")
        print(
            f"Accountant Balance: {self._format_amount(report.accountant_balance, report.decimals)}"
        )

        print("\n=== STRATEGIES ===")
        print(f"Strategy Count: {report.strategy_count}")
        print(f"Queue Has Duplicates: {report.queue_has_duplicates}")
        print(f"Max Concentration: {report.max_concentration_bps / 100:.2f}%")

        for i, s in enumerate(report.strategies, 1):
            print(f"\nStrategy {i}: {s.get('address')}")
            print(
                f"  Current Debt: {self._format_amount(s.get('current_debt'), report.decimals)}"
            )
            print(
                f"  Max Debt: {self._format_amount(s.get('max_debt'), report.decimals)}"
            )
            print(f"  Concentration: {s.get('concentration_bps') / 100:.2f}%")
            print(
                f"  Vault Days Since Report (vault.last_report): {s.get('vault_days_since_report')}"
            )
            print(
                f"  Strategy Days Since Report (strategy.lastReport): {s.get('strategy_days_since_report')}"
            )
            print(
                f"  Strategy Total Assets: {self._format_amount(s.get('strategy_total_assets'), report.decimals)}"
            )
            print(
                f"  Debt vs Assets Delta: {self._format_amount(abs(s.get('debt_vs_strategy_assets_delta')), report.decimals)}"
            )
            print(f"  Is Shutdown: {s.get('strategy_is_shutdown')}")
            print(
                f"  Management: {s.get('strategy_management')} ({'contract' if s.get('strategy_management_is_contract') else 'EOA'})"
            )
            print(
                f"  Keeper: {s.get('strategy_keeper')} ({'contract' if s.get('strategy_keeper_is_contract') else 'EOA'})"
            )
            print(
                f"  Emergency Admin: {s.get('strategy_emergency_admin')} ({'contract' if s.get('strategy_emergency_admin_is_contract') else 'EOA'})"
            )
            print(
                f"  Performance Fee: {s.get('strategy_performance_fee_bps') / 100:.2f}%"
            )
            print(
                f"  Profit Unlock Days: {s.get('strategy_profit_max_unlock_time') / 86400:.1f}"
            )

        print("\n=== GOVERNANCE / CONTROL ===")
        print(f"Role Manager: {report.role_manager}")
        print(f"Accountant: {report.accountant}")
        print(
            f"Governance: {report.governance} ({'contract' if report.governance_is_contract else 'EOA'})"
        )
        print(
            f"Management: {report.management} ({'contract' if report.management_is_contract else 'EOA'})"
        )
        print(f"Keeper: {report.keeper}")
        print(
            f"Fee Manager: {report.fee_manager} ({'contract' if report.fee_manager_is_contract else 'EOA'})"
        )
        print(f"Pending Governance: {report.pending_governance}")
        print(f"Open Roles Mask: {report.open_roles_mask}")
        print(f"Has Permissionless Role: {report.has_any_permissionless_role}")

        # New section: Strategy Fund Flow Analysis
        print("\n=== STRATEGY FUND FLOW ANALYSIS ===")
        for i, flow in enumerate(report.strategy_fund_flows, 1):
            print(f"\nStrategy {i}: {flow.get('strategy')}")
            print(f"  Fund Flow: {flow.get('fund_flow_summary')}")
            print(
                f"  Idle Asset Balance: {self._format_amount(flow.get('idle_balance', 0), report.decimals)}"
            )

            if flow.get("approvals"):
                print(f"  Approvals Detected ({len(flow.get('approvals'))}):")
                for approval in flow.get("approvals"):
                    unlimited_tag = (
                        " [UNLIMITED]" if approval.get("is_unlimited") else ""
                    )
                    print(
                        f"    → {approval.get('spender_name')}: {approval.get('allowance_formatted')}{unlimited_tag}"
                    )
                    print(f"      Spender: {approval.get('spender')}")
            else:
                print(f"  Approvals Detected: None to known protocols")

            if flow.get("token_holdings"):
                print(f"  Receipt Tokens Held ({len(flow.get('token_holdings'))}):")
                for holding in flow.get("token_holdings"):
                    print(
                        f"    → {holding.get('token_name')} ({holding.get('protocol')}): {holding.get('balance_formatted')}"
                    )
                    print(f"      Token: {holding.get('token')}")
            else:
                print(f"  Receipt Tokens Held: None detected")

            if flow.get("detected_protocols"):
                print(
                    f"  Detected Protocols: {', '.join(flow.get('detected_protocols'))}"
                )
            else:
                print(
                    f"  Detected Protocols: Unable to identify (may be custom/unknown protocol)"
                )


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Yearn V3 Vault Monitor")
    parser.add_argument("vault_address", help="Yearn V3 vault address")
    parser.add_argument(
        "--rpc", default="https://ethereum.publicnode.com", help="RPC URL"
    )
    parser.add_argument(
        "--user", help="Optional user address (currently unused in monitor mode)"
    )

    args = parser.parse_args()

    checker = YearnV3RiskChecker(args.rpc)
    report = checker.check_vault(args.vault_address, args.user)
    checker.print_report(report)


if __name__ == "__main__":
    main()
