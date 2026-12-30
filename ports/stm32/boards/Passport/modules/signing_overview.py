# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# signing_overview.py - A transaction on one page: where its coins come from and go

OTHER_WALLETS = 'Other wallets'
# Rows listed one by one. Past this, the first ones, then the rest summed in one row.
MAX_ROWS = 30
# With more rows than this, the first screen sums them instead.
FIRST_SCREEN_ROWS = 3


class Rows:
    # A group of outputs, keeping at most MAX_ROWS rows whatever their number.
    def __init__(self, own):
        self.own = own
        self.rows = []
        self.count = 0
        self.total = 0
        self.warn = False
        self.rest = 0
        self.rest_warn = False

    def add(self, label, value, warn):
        self.count += 1
        self.total += value
        self.warn = self.warn or warn
        if self.count >= MAX_ROWS:
            self.rest += value
            self.rest_warn = self.rest_warn or warn
        if self.count <= MAX_ROWS:
            self.rows.append((label, value, self.own, warn))

    def shown(self):
        if self.count <= MAX_ROWS:
            return self.rows
        return self.rows[:MAX_ROWS - 1] + [
            ('+{} more'.format(self.count - MAX_ROWS + 1), self.rest, self.own, self.rest_warn)]

    def summed(self, name):
        if self.count == 1:
            return self.rows[0]
        return name.format(self.count), self.total, self.own, self.warn


def source_name(psbt, inp):
    from utils import get_account_by_number

    if not inp.num_our_keys:
        return OTHER_WALLETS
    if psbt.active_policy:
        return psbt.active_policy.name
    if inp.is_multisig:
        return psbt.active_multisig.name if psbt.active_multisig else OTHER_WALLETS
    # Our key's derivation: xfp, purpose', coin', account', ...
    for path in list(inp.subpaths.values()) + [path for path, _ in inp.tap_subpaths.values()]:
        if path[0] == psbt.my_xfp and len(path) > 3:
            account = get_account_by_number(path[3] & 0x7fffffff, psbt.my_xfp)
            if account:
                return account['name']
    return 'Other accounts'


class Overview:
    # Built from what validation and change verification decided, as the review pages
    # are. The inputs are counted as they are read, so the size doesn't grow with them.
    def __init__(self, psbt):
        from flows.sign_psbt_common_flow import FEE_WARNINGS
        from policy_display import compatible_path_indexes, policy_paths, _path_name

        policy = psbt.active_policy
        # [name, coins, total, whether the total is unverified], in the order seen.
        self.sources = []
        named = {}
        # One bit per policy path one of our policy inputs can use, None without one.
        usable = None
        for index, txin in psbt.input_iter():
            inp = psbt.inputs[index]
            name = source_name(psbt, inp)
            source = named.get(name)
            if source is None:
                source = named[name] = [name, 0, 0, False]
                self.sources.append(source)
            source[1] += 1
            source[2] += inp.amount
            # The amounts the fee can't vouch for.
            if not psbt.fee_is_verified and inp.is_segwit and not inp.amount_proven:
                source[3] = True
            plan = inp.policy_spend_plan
            if plan and policy and plan.policy_id == policy.policy_id:
                bits = 0
                for path_index in compatible_path_indexes(
                        policy, psbt.txn_version, psbt.lock_time, txin.nSequence,
                        plan.leaves if policy.context == 'tr' else None):
                    bits |= 1 << path_index
                # The transaction is only valid if each input can use a path.
                usable = bits if usable is None else (usable | bits if usable and bits else 0)

        # Names of the paths, empty if an input has none: None without a policy input.
        self.paths = None
        if usable is not None:
            self.paths = [_path_name(path) for path_index, path in enumerate(policy_paths(policy))
                          if usable >> path_index & 1]

        suspicious = [warning[1][0] for warning in psbt.warnings if warning[0] == 'Suspicious Change Outputs']
        change_count = sum(1 for output in psbt.outputs if output.is_change)
        self.sends = Rows(False)
        self.own = Rows(True)
        number = change_number = 0
        for index, txo in psbt.output_iter():
            if psbt.self_send:
                number += 1
                self.own.add('Self-Send {}'.format(number), txo.nValue, index in suspicious)
            elif psbt.outputs[index].is_change:
                change_number += 1
                self.own.add('Change {}'.format(change_number) if change_count > 1 else 'Change',
                             txo.nValue, index in suspicious)
            else:
                number += 1
                self.sends.add('OP_RETURN' if txo.scriptPubKey[:1] == b'\x6a' else 'Output {}'.format(number),
                               txo.nValue, False)

        fee = psbt.calculate_fee()
        self.fee = fee if psbt.fee_is_verified and fee is not None else None
        self.fee_warn = any(warning[0] in FEE_WARNINGS for warning in psbt.warnings)
        self.warnings = len(psbt.warnings)
        self.self_send = psbt.self_send

    def total(self):
        # What the transaction spends, None if unverified.
        if any(unverified for _, _, _, unverified in self.sources):
            return None
        return sum(total for _, _, total, _ in self.sources)

    def rows(self):
        # The rows of the first screen, and the ones its last row sums, if any. Each is
        # (label, value or None if unverified, whether it's ours, whether it has a warning).
        fee = ('Fee', self.fee, False, self.fee_warn)
        rows = self.sends.shown() + self.own.shown() + [fee]
        if len(rows) <= FIRST_SCREEN_ROWS:
            return rows, []
        sends = self.sends.summed('{} outputs') if self.sends.count else None
        own = self.own.summed('{} Self-Sends' if self.self_send else '{} x Change') if self.own.count else None
        # The outputs last, unless only the change is several.
        if sends and (self.sends.count > 1 or self.own.count < 2):
            return ([own] if own else []) + [fee, sends], self.sends.shown()
        return ([sends] if sends else []) + [fee, own], self.own.shown()

    def footer(self):
        # Warnings always show. The others only if the page has room for them.
        if self.warnings:
            return '{} warning{} follow{}'.format(
                self.warnings, 's' if self.warnings > 1 else '', '' if self.warnings > 1 else 's')
        if self.self_send:
            return 'Sending to yourself'
        return None if self.own.count else 'No change output'
