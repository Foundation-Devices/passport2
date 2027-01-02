# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""User-facing PSBT messages kept separate from parser diagnostics."""


# Shown when Passport runs out of memory for a transaction. The free memory may also be in pieces
# too small for even one coin, which a restart fixes.
TOO_LARGE = ('Passport ran out of memory. Restart Passport and try again. '
             "If that doesn't help, spend fewer coins using coin control or use a shorter OP_RETURN message.")


def format_psbt_error(message):
    """Return a friendly explanation and, when useful, the original detail."""
    message = str(message or 'Unknown PSBT error')
    lower = message.lower()

    if ('missing redeem/witness script' in lower or
            'need witness script' in lower):
        if 'output' in lower:
            friendly = ('This transaction is missing details Passport needs to check your change. '
                        'Export it again from your software wallet.')
        else:
            friendly = ('This transaction is missing details Passport needs to check the coins being spent. '
                        'Export it again from your software wallet.')
        return friendly, message

    if ('unknown registered wallet policy' in lower or
            'without a registered wallet policy' in lower):
        return (
            "This transaction uses a wallet policy that isn't on Passport yet. Export the policy from your "
            'software wallet, import it on Passport, then try again.',
            message,
        )

    if (lower.startswith('unknown multisig wallet') or
            'do not match any existing wallet' in lower):
        return (
            "This transaction uses a multisig wallet that isn't on Passport yet. Export the wallet from your "
            'software wallet, import it on Passport, then try again.',
            message,
        )

    if (lower.startswith('this multisig wallet needs your approval') or
            lower.startswith("this multisig wallet can't be verified") or
            lower.startswith('this multisig wallet is saved for')):
        # It already says what to do.
        return message, None

    if lower.startswith('my xfp not involved'):
        # Raised only when an input names this Passport's key, so the key is the right one.
        return (
            "This transaction lists a multisig wallet that doesn't include this Passport. Check your "
            "software wallet's setup, then export the transaction again.",
            message,
        )

    if ' is on another network: ' in lower:
        return (
            'This transaction is for a different network from the one Passport is set to. Check the '
            'network in Settings > Bitcoin > Network, then try again.',
            message,
        )

    if 'wallet policy change output does not match' in lower:
        return (
            "The change in this transaction doesn't go back to your wallet. Don't sign it. Check your "
            "software wallet's setup, then create the transaction again.",
            message,
        )

    if ('does not match the registered policy' in lower or
            'do not match the registered policy' in lower or
            'registered policy belongs to another seed' in lower or
            'matches multiple wallet policies' in lower):
        return (
            "This transaction doesn't match the wallet policy or key on this Passport. Don't sign it. Make "
            'sure the policy is the same in your software wallet and on Passport, then create the '
            'transaction again.',
            message,
        )

    if ('multiple wallet policies' in lower or
            'mix registered wallet policy' in lower or
            'mix multisig and single-sig' in lower or
            'mix legacy multisig and registered wallet policy' in lower):
        return (
            'This transaction spends coins from more than one wallet. Create a new transaction that spends '
            'from one wallet only, then try again.',
            message,
        )

    if 'unknown payment script' in lower:
        return "This transaction has an output that Passport can't show, so it can't be signed.", message

    if lower.startswith('transaction is already fully signed'):
        return 'This transaction is already fully signed. Check its status in your software wallet.', message

    if lower.startswith('invalid psbt:'):
        return (
            "Passport couldn't read this transaction. Create a new one in your software wallet and try again.",
            message,
        )

    if lower.startswith('transaction is too complex'):
        # Validation adds the memory error after a colon.
        return TOO_LARGE, message.split(':', 1)[1].strip() if ':' in message else None

    return (
        "Passport couldn't check this transaction, so it's not safe to sign. Create a new one in your "
        'software wallet and try again.',
        message,
    )


def format_signed_psbt_message(updated_path, finalized_path=None, txid=None):
    """Explain exactly what Passport produced and what the user should do next."""
    lines = [
        'Signed file',
        str(updated_path),
        '',
        'Next step',
    ]
    if finalized_path:
        lines.extend([
            'Open this file in your software wallet to send the transaction.',
            '',
            'Passport also saved a ready-to-send copy:',
            str(finalized_path),
        ])
        if txid:
            lines.extend(['', 'Transaction ID', str(txid)])
    else:
        lines.append('Open this file in your software wallet to add any remaining signatures and send the '
                     'transaction.')
    return '\n'.join(lines)


# nLockTime values at or above this are Unix times; below it, block heights.
LOCKTIME_THRESHOLD = 500000000
SEQUENCE_FINAL = 0xffffffff
# BIP68 relative lock fields of an input's nSequence.
SEQUENCE_DISABLE_FLAG = 1 << 31
SEQUENCE_TYPE_FLAG = 1 << 22
SEQUENCE_VALUE_MASK = 0xffff
SEQUENCE_SECONDS_PER_UNIT = 512


# Most runs of input numbers that input_numbers() lists. Up to 20 inputs never have more.
MAX_INPUT_RUNS = 10


def input_numbers(marked, count):
    """Return which of count inputs are marked, one bit each: "Input 2" or "Inputs 1, 4-9",
    where a run of three or more is a range. Past MAX_INPUT_RUNS it only says how many, as
    "354 of 700 inputs": a list of hundreds takes many screens to scroll through, and the
    heap may have no block for it on every page that starts with it."""
    runs = []
    total = 0
    start = None
    for index in range(count + 1):
        if index < count and marked[index >> 3] & (1 << (index & 7)):
            total += 1
            if start is None:
                start = index
        elif start is not None:
            if len(runs) <= MAX_INPUT_RUNS:
                size = index - start
                runs.append(str(index) if size == 1 else
                            '{}{}{}'.format(start + 1, ', ' if size == 2 else '-', index))
            start = None
    if len(runs) > MAX_INPUT_RUNS:
        return '{} of {} inputs'.format(total, count)
    return '{} {}'.format('Inputs' if total > 1 else 'Input', ', '.join(runs))


def timelock_warnings(txn_version, lock_time, sequences):
    """Return review warnings for timelocks that delay when the transaction can confirm.

    Wallets routinely set nLockTime to the current block height, and Passport
    doesn't know the current height, so a height lock can't be told apart from
    one far in the future. Only a lock to a date, and a relative lock on an
    input, are flagged: wallets rarely set either.
    """
    warnings = []
    if lock_time >= LOCKTIME_THRESHOLD and any(sequence != SEQUENCE_FINAL for sequence in sequences):
        warnings.append(('Timelock', "This transaction can't be confirmed until after {} UTC.".format(
            format_utc_time(lock_time))))

    # Relative locks apply from version 2 on (BIP68). The inputs that wait as long share a
    # line, kept as one bit each: a line per input, for hundreds of them, would leave the
    # heap in pieces too small to go on.
    waits = []
    if txn_version >= 2:
        count = len(sequences)
        for index, sequence in enumerate(sequences):
            value = sequence & SEQUENCE_VALUE_MASK
            if sequence & SEQUENCE_DISABLE_FLAG or not value:
                continue
            if sequence & SEQUENCE_TYPE_FLAG:
                wait = format_duration(value * SEQUENCE_SECONDS_PER_UNIT)
            else:
                wait = '{} block{}'.format(value, '' if value == 1 else 's')
            for known, marked in waits:
                if known == wait:
                    break
            else:
                marked = bytearray((count + 7) // 8)
                waits.append((wait, marked))
            marked[index >> 3] |= 1 << (index & 7)
    if waits:
        warnings.append(('Relative Timelock',
                         "This transaction can't be confirmed until these inputs have waited this long "
                         'after they were confirmed:\n\n' +
                         '\n'.join('{}: {}'.format(input_numbers(marked, count), wait)
                                   for wait, marked in waits)))
    return warnings


def format_utc_time(timestamp):
    """Format a Unix time as YYYY-MM-DD HH:MM.

    utime counts from 2000 on this port, so the date is computed here
    (Howard Hinnant's civil-from-days).
    """
    days, seconds = divmod(timestamp, 86400)
    days += 719468
    era = days // 146097
    day_of_era = days - era * 146097
    year_of_era = (day_of_era - day_of_era // 1460 + day_of_era // 36524 - day_of_era // 146096) // 365
    day_of_year = day_of_era - (365 * year_of_era + year_of_era // 4 - year_of_era // 100)
    month_index = (5 * day_of_year + 2) // 153
    day = day_of_year - (153 * month_index + 2) // 5 + 1
    month = month_index + 3 if month_index < 10 else month_index - 9
    year = year_of_era + era * 400 + (1 if month <= 2 else 0)
    return '{:04d}-{:02d}-{:02d} {:02d}:{:02d}'.format(year, month, day, seconds // 3600, seconds % 3600 // 60)


def format_duration(seconds):
    """Round seconds to the largest whole unit, e.g. 'about 2 days'."""
    for unit, size in (('day', 86400), ('hour', 3600), ('minute', 60)):
        if seconds >= size:
            count = (seconds + size // 2) // size
            return 'about {} {}{}'.format(count, unit, '' if count == 1 else 's')
    return '{} seconds'.format(seconds)
