# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Human-readable, bounded presentation of registered wallet policies.

The strings in this module are derived exclusively from the policy AST that
Passport already validated.  Coordinator-supplied descriptions must never be
used in place of this analysis: a hostile description could otherwise conceal
different spending conditions in the descriptor.
"""

from miniscript import iter_policy_keys, policy_timelocks


_WRAPPERS = ('a', 's', 'c', 'd', 'v', 'j', 'n')
_AND = ('and_v', 'and_b')
_OR = ('or_b', 'or_c', 'or_d', 'or_i')


def _highlight(text):
    """Use Passport's standard teal emphasis, with a host-test fallback.

    The monochrome palette maps HIGHLIGHT_TEXT_HEX to black, so these markers
    preserve the existing readable hierarchy without adding a color-only cue.
    """
    try:
        from styles.colors import HIGHLIGHT_TEXT_HEX
    except ImportError:  # pragma: no cover - CPython host tests have no LVGL
        HIGHLIGHT_TEXT_HEX = 0x00bdcd
    return '#{:06x} {}#'.format(HIGHLIGHT_TEXT_HEX, text)


def _group_number(value):
    text = str(value)
    parts = []
    while len(text) > 3:
        parts.insert(0, text[-3:])
        text = text[:-3]
    parts.insert(0, text)
    return ','.join(parts)


def format_fingerprint(fingerprint):
    text = fingerprint.upper()
    return ' '.join(text[index:index + 4] for index in range(0, len(text), 4))


def _escape(text):
    # LVGL uses # as an inline recolor delimiter. Signer names are local and
    # validated, but still need escaping before they enter a recolor-enabled label.
    return text.replace('#', '##')


def _plural(value, singular, plural=None):
    return '{} {}'.format(value, singular if value == 1 else (plural or singular + 's'))


def _about_duration(seconds):
    # These are intentionally approximate. Block-based locks are not wall-clock
    # guarantees, and time-based BIP68 locks are quantized in 512-second units.
    units = (
        (31557600, 'year'),
        (2629800, 'month'),
        (604800, 'week'),
        (86400, 'day'),
        (3600, 'hour'),
        (60, 'minute'),
    )
    for position, (size, name) in enumerate(units):
        if seconds >= size:
            count = seconds // size
            parts = [_plural(count, name)]
            if position + 1 < len(units):
                next_size, next_name = units[position + 1]
                remainder = seconds - count * size
                next_count = int((remainder + next_size // 2) // next_size)
                if next_count:
                    # Carry a rounded sub-unit into the primary unit. This is
                    # especially important for 11 months 29 days -> 1 year.
                    ratio = int((size + next_size // 2) // next_size)
                    if next_count >= ratio:
                        count += 1
                        parts = [_plural(count, name)]
                    else:
                        parts.append(_plural(next_count, next_name))
            return 'about ' + ' '.join(parts)
    return _plural(seconds, 'second')


def _utc_date(timestamp):
    # Bitcoin uses Unix seconds, while STM32 utime starts in 2000. Convert
    # directly so dates before 2000 also work on ports with unsigned time_t.
    # BIP379 limits absolute locks to signed 31-bit values (through 2038).
    if not 0 <= timestamp < 0x80000000:
        return None
    days = timestamp // 86400
    year = 1970
    while True:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        year_days = 366 if leap else 365
        if days < year_days:
            break
        days -= year_days
        year += 1
    month = 1
    for month_days in (31, 29 if leap else 28, 31, 30, 31, 30,
                       31, 31, 30, 31, 30, 31):
        if days < month_days:
            break
        days -= month_days
        month += 1
    return '{:04d}-{:02d}-{:02d} UTC'.format(year, month, days + 1)


def describe_timelock(kind, value):
    """Return (short description, exact value, explanatory detail)."""
    if kind == 'older':
        if value & (1 << 22):
            units = value & 0xffff
            seconds = units * 512
            exact = '{} seconds'.format(_group_number(seconds))
            if value != ((1 << 22) | units):
                exact += ' (encoded as older({}))'.format(value)
            return (
                _about_duration(seconds),
                exact,
                'The timer starts separately when each coin confirms.',
            )
        blocks = value & 0xffff
        exact = '{} {}'.format(_group_number(blocks),
                               'block' if blocks == 1 else 'blocks')
        if value != blocks:
            exact += ' (encoded as older({}))'.format(value)
        return (
            _about_duration(blocks * 600),
            exact,
            'The timer starts separately when each coin confirms.',
        )
    if value < 500000000:
        return (
            'block {}'.format(_group_number(value)),
            'absolute block height',
            'This condition uses a blockchain height, not the age of each coin.',
        )
    date = _utc_date(value)
    return (
        date or 'Unix time {}'.format(_group_number(value)),
        'Unix timestamp {}'.format(_group_number(value)),
        'This condition uses an absolute time, not the age of each coin.',
    )


def _unwrap(node):
    while node.kind in _WRAPPERS and len(node.args) == 1:
        node = node.args[0]
    return node


def _split_alternatives(node):
    node = _unwrap(node)
    if node.kind in _OR:
        result = []
        for child in node.args:
            result.extend(_split_alternatives(child))
        return result
    return [node]


def _key_indexes(node):
    result = []
    for key in iter_policy_keys(node):
        if key.index not in result:
            result.append(key.index)
    return tuple(result)


def _can_satisfy_without_key(node, key_index):
    """Whether a positive satisfaction can omit key_index.

    ``None`` means the conditional structure cannot be summarized safely.  The
    UI reports that uncertainty instead of claiming Passport is required.
    """
    node = _unwrap(node)
    kind = node.kind
    if kind in ('pk_k', 'pk_h'):
        return node.value.index != key_index
    if kind in ('older', 'after', '1'):
        return True
    if kind == '0':
        return False
    if kind in ('multi', 'multi_a'):
        available = sum(1 for key in node.args if key.index != key_index)
        return available >= node.value
    if kind in _AND:
        values = [_can_satisfy_without_key(child, key_index) for child in node.args]
        if False in values:
            return False
        if None in values:
            return None
        return True
    if kind in _OR:
        values = [_can_satisfy_without_key(child, key_index) for child in node.args]
        if True in values:
            return True
        if None in values:
            return None
        return False
    if kind == 'thresh':
        values = [_can_satisfy_without_key(child, key_index) for child in node.args]
        possible = sum(1 for value in values if value is True)
        unknown = sum(1 for value in values if value is None)
        if possible >= node.value:
            return True
        if possible + unknown < node.value:
            return False
        return None
    if kind == 'andor':
        # Correctly describing the dissatisfaction branch requires more than a
        # Boolean authorization tree. Keep the display structural and cautious.
        return None
    return None


def _simple_requirements(node):
    """Flatten a path made only from AND, keys, and timelocks."""
    node = _unwrap(node)
    if node.kind in _AND:
        result = []
        for child in node.args:
            flattened = _simple_requirements(child)
            if flattened is None:
                return None
            result.extend(flattened)
        return result
    if node.kind in ('pk_k', 'pk_h', 'older', 'after'):
        return [node]
    return None


def _key_line(policy, key_index, recovery=False):
    return '{} - {}'.format(
        _key_role(policy, key_index, recovery),
        format_fingerprint(policy.keys[key_index].fingerprint))


def _key_role(policy, key_index, recovery=False):
    if key_index in policy.owned_key_indexes:
        role = 'This Passport'
    elif policy.key_names[key_index]:
        role = _escape(policy.key_names[key_index])
    elif recovery:
        role = 'Recovery key'
    else:
        role = 'Key {}'.format(key_index + 1)
    return role


def _format_condition(node, policy, depth=0, recovery=False):
    node = _unwrap(node)
    indent = '  ' * min(depth, 4)
    child_indent = '  ' * min(depth + 1, 4)
    kind = node.kind

    if kind in ('pk_k', 'pk_h'):
        return [indent + _key_line(policy, node.value.index, recovery)]
    if kind in ('older', 'after'):
        short, exact, _ = describe_timelock(kind, node.value)
        prefix = 'Wait ' if kind == 'older' else 'After '
        return [indent + prefix + short,
                child_indent + '(' + exact + ')']
    if kind in ('multi', 'multi_a'):
        lines = [indent + '{} of {} keys'.format(node.value, len(node.args))]
        for key in node.args:
            lines.append(child_indent + '- ' + _key_line(policy, key.index, recovery))
        return lines
    if kind in _AND:
        lines = [indent + 'All of']
        for child in node.args:
            child_lines = _format_condition(child, policy, depth + 1, recovery)
            if child_lines:
                child_lines[0] = child_indent + '- ' + child_lines[0].lstrip()
            lines.extend(child_lines)
        return lines
    if kind in _OR:
        lines = [indent + 'Any one of']
        for child in node.args:
            child_lines = _format_condition(child, policy, depth + 1, recovery)
            if child_lines:
                child_lines[0] = child_indent + '- ' + child_lines[0].lstrip()
            lines.extend(child_lines)
        return lines
    if kind == 'thresh':
        lines = [indent + '{} of {} conditions'.format(
            node.value, len(node.args))]
        for child in node.args:
            child_lines = _format_condition(child, policy, depth + 1, recovery)
            if child_lines:
                child_lines[0] = child_indent + '- ' + child_lines[0].lstrip()
            lines.extend(child_lines)
        return lines
    if kind == 'andor':
        lines = [indent + 'Conditional path', child_indent + 'If']
        lines.extend(_format_condition(node.args[0], policy, depth + 2, recovery))
        lines.append(child_indent + 'Then also')
        lines.extend(_format_condition(node.args[1], policy, depth + 2, recovery))
        lines.append(child_indent + 'Otherwise')
        lines.extend(_format_condition(node.args[2], policy, depth + 2, recovery))
        return lines
    if kind == '1':
        return [indent + 'No additional condition']
    if kind == '0':
        return [indent + 'Unavailable branch']
    # This should be unreachable for the currently accepted profile. Keeping a
    # precise fragment name is safer than silently omitting a future fragment.
    return [indent + 'Advanced condition: ' + kind]


def _make_path(node, leaf):
    # Only locks in the outer conjunction are unconditionally required.
    # Nested alternatives and thresholds stay structural; enumerating all
    # satisfactions could grow exponentially with the policy size.
    locks = tuple((item.kind, item.value) for item in _flatten_conjunction(node)
                  if item.kind in ('older', 'after'))
    return {
        'node': node,
        'keys': _key_indexes(node),
        'locks': locks,
        'conditional_locks': locks != tuple(policy_timelocks(node)),
        # In a Taproot policy, the position of the leaf it's in, or None for the
        # key path. A signature for one leaf can't be used in another.
        'leaf': leaf,
    }


def _taproot_key_path(policy):
    # The key path, as a spending path of its own: the internal key alone can spend
    # this way at any time, without any of the leaves' conditions. Liana's
    # unspendable key, the only key without an origin, leaves no key path.
    if policy.keys[policy.internal_key.index].fingerprint is None:
        return None
    from miniscript import Node
    return Node('c', (Node('pk_k', value=policy.internal_key),))


def policy_paths(policy):
    paths = []
    if policy.context == 'tr':
        key_path = _taproot_key_path(policy)
        if key_path is not None:
            paths.append(_make_path(key_path, None))
        for position, leaf in enumerate(policy.leaves):
            for node in _split_alternatives(leaf):
                paths.append(_make_path(node, position))
    else:
        for node in _split_alternatives(policy.miniscript):
            paths.append(_make_path(node, None))
    # Descriptors preserve script order, not human priority. Coordinators such
    # as Liana may serialize a delayed recovery branch before the immediately
    # available branch. Keep each group stable, but review paths without
    # unconditional locks before paths gated by a timelock.
    return tuple(sorted(paths, key=lambda path: 1 if path['locks'] else 0))


def _classify_simple_inheritance(policy, paths):
    script_paths = paths
    if len(script_paths) != 2:
        return None
    owned = policy.owned_key_indexes[0]
    primary = None
    recovery = None
    for path in script_paths:
        requirements = _simple_requirements(path['node'])
        if requirements is None:
            return None
        keys = [item.value.index for item in requirements
                if item.kind in ('pk_k', 'pk_h')]
        locks = [(item.kind, item.value) for item in requirements
                 if item.kind in ('older', 'after')]
        if keys == [owned] and not locks:
            primary = path
        elif len(keys) == 1 and keys[0] != owned and len(locks) == 1 and locks[0][0] == 'older':
            recovery = path
    if primary is None or recovery is None:
        return None
    return primary, recovery


def _script_type(policy):
    return 'Taproot (P2TR)' if policy.context == 'tr' else 'Native SegWit (P2WSH)'


def _network_name(policy):
    return 'Bitcoin' if policy.network == 'BTC' else 'Bitcoin Testnet'


def _path_requires_passport(policy, path):
    result = _can_satisfy_without_key(path['node'], policy.owned_key_indexes[0])
    if result is None:
        return None
    return not result


def _passport_role(policy, path):
    requires = _path_requires_passport(policy, path)
    if requires is True:
        return 'required'
    if requires is None:
        return 'review details'
    if any(index in policy.owned_key_indexes for index in path['keys']):
        return 'optional'
    return 'not used'


def _simple_path_pages(policy, simple):
    primary, recovery = simple
    owned = policy.keys[policy.owned_key_indexes[0]]
    recovery_index = recovery['keys'][0]
    recovery_key = policy.keys[recovery_index]
    lock_kind, lock_value = recovery['locks'][0]
    short, exact, detail = describe_timelock(lock_kind, lock_value)
    recovery_name = _escape(policy.key_names[recovery_index]) or 'Recovery key'
    primary_page = (
        '{}\n\n'
        'Passport can authorize spending by itself.\n'
        'No recovery delay is required.\n\n'
        '{}\n{}\n\n'
        'This key matches the seed currently loaded on Passport.'
    ).format('Spend with Passport', 'Passport key',
             format_fingerprint(owned.fingerprint))
    recovery_page = (
        '{}\n\n'
        '{} can spend by itself\n{}\nafter each coin confirms.\n\n'
        '{}\n{}\n\n'
        'Passport can still spend by itself after the recovery key becomes available.\n\n'
        '{}\n{}'
    ).format('Spend with the recovery key', recovery_name, _highlight(short),
             _highlight('Exact delay'), exact, 'Recovery key',
             format_fingerprint(recovery_key.fingerprint))
    timing_page = (
        '{}\n\n'
        '{}\n\n'
        'Block timing varies. Spending and returning change creates a new coin and restarts its timer.'
    ).format('How the recovery delay works', detail)
    return (primary_page, recovery_page, timing_page)


def suggested_key_name(policy, key_index):
    paths = policy_paths(policy)
    simple = _classify_simple_inheritance(policy, paths)
    if simple and key_index == simple[1]['keys'][0]:
        return 'Recovery key'
    return 'Key {}'.format(key_index + 1)


def _flatten_conjunction(node):
    """Return top-level AND requirements without changing their meaning."""
    node = _unwrap(node)
    if node.kind not in _AND:
        return [node]
    result = []
    for child in node.args:
        result.extend(_flatten_conjunction(child))
    return result


def _key_threshold(node):
    """Return (required, key indexes) for a keys-only threshold."""
    node = _unwrap(node)
    if node.kind in ('pk_k', 'pk_h'):
        return 1, (node.value.index,)
    if node.kind in ('multi', 'multi_a'):
        return node.value, tuple(key.index for key in node.args)
    if node.kind == 'thresh':
        indexes = []
        for child in node.args:
            child = _unwrap(child)
            if child.kind not in ('pk_k', 'pk_h'):
                return None
            indexes.append(child.value.index)
        return node.value, tuple(indexes)
    return None


def _path_key_threshold(path):
    """Return a simple threshold for the path, when it has one."""
    requirements = _flatten_conjunction(path['node'])
    key_groups = []
    for requirement in requirements:
        requirement = _unwrap(requirement)
        if requirement.kind in ('older', 'after'):
            continue
        threshold = _key_threshold(requirement)
        if threshold is None:
            return None
        key_groups.append(threshold)

    if not key_groups:
        return None

    # Separate ANDed key checks are equivalent to requiring every listed key.
    if len(key_groups) > 1:
        if any(required != 1 or len(indexes) != 1
               for required, indexes in key_groups):
            return None
        indexes = tuple(indexes[0] for _, indexes in key_groups)
        required = len(indexes)
    else:
        required, indexes = key_groups[0]

    return required, indexes


def _friendly_key_path(policy, path):
    """Summarize common key thresholds without parser-shaped indentation."""
    threshold = _path_key_threshold(path)
    if threshold is None:
        return None
    required, indexes = threshold

    if required == len(indexes) == 1:
        summary = 'This key must sign'
    elif required == len(indexes) == 2:
        summary = 'Both keys must sign'
    elif required == len(indexes):
        summary = 'All {} keys must sign'.format(len(indexes))
    elif required == 1:
        summary = 'Any 1 of {} keys must sign'.format(len(indexes))
    else:
        summary = 'Any {} of {} keys must sign'.format(required, len(indexes))

    lines = [summary]
    for key_index in indexes:
        lines.extend([
            '',
            _key_role(policy, key_index),
            format_fingerprint(policy.keys[key_index].fingerprint),
        ])
    return lines


def _path_name(path):
    if path['conditional_locks']:
        name = 'Conditional timing'
    elif len(path['locks']) == 1:
        name = 'After {}'.format(describe_timelock(*path['locks'][0])[0])
    elif path['locks']:
        name = 'Delayed spending'
    else:
        name = 'Spend now'

    threshold = _path_key_threshold(path)
    if threshold is not None:
        required, indexes = threshold
        name += ' ({}-of-{})'.format(required, len(indexes))
    return name


def compatible_path_indexes(policy, tx_version, lock_time, sequence, leaves=None, paths=None):
    """Return paths whose timelocks are permitted by the transaction fields.

    This does not claim that a timelock has matured. It only rules out paths
    whose unconditional locks the signed transaction cannot satisfy. Nested
    conditional locks are shown structurally and do not exclude the whole path.

    For a Taproot input, leaves lists where Passport signs, as a spend plan does:
    a signature can only be used in its own leaf, or the key path.

    paths is policy_paths(policy), for a caller that asks about many inputs.
    """
    compatible = []
    for index, path in enumerate(paths or policy_paths(policy)):
        allowed = leaves is None or path['leaf'] in leaves
        for kind, value in path['locks']:
            if kind == 'older':
                # BIP68/112: version 2, disable flag clear, matching time or
                # height units, and a sequence value at least as large.
                if tx_version < 2 or sequence & (1 << 31):
                    allowed = False
                    break
                type_flag = 1 << 22
                if sequence & type_flag != value & type_flag or \
                        sequence & 0xffff < value & 0xffff:
                    allowed = False
                    break
            elif kind == 'after':
                # BIP65: a final sequence disables locktime, and height/time
                # lock types cannot be mixed.
                if sequence == 0xffffffff or \
                        (lock_time < 500000000) != (value < 500000000) or \
                        lock_time < value:
                    allowed = False
                    break
        if allowed:
            compatible.append(index)
    return tuple(compatible)


def signed_path_indexes(policy, leaves, paths=None):
    """Return the Taproot paths Passport's signatures are for: those with one of its
    keys, in a leaf the spend plan signs or the key path. Timelocks aren't checked.
    paths is as above."""
    return tuple(index for index, path in enumerate(paths or policy_paths(policy))
                 if path['leaf'] in leaves and
                 any(key in policy.owned_key_indexes for key in path['keys']))


def _generic_path_page(policy, path):
    requires = _path_requires_passport(policy, path)
    locks = path['locks']
    conditional = path['conditional_locks']
    if conditional:
        heading = 'Conditional timing'
    elif locks:
        heading = 'Delayed spending'
    else:
        heading = 'Spend now'
    lines = [_highlight(heading) if not locks and not conditional else heading, '']

    if conditional:
        lines.extend(['Timing depends on the branch used.',
                      'Review all conditions below.', ''])
    elif locks:
        for lock_position, (kind, value) in enumerate(locks):
            short, exact, _ = describe_timelock(kind, value)
            if lock_position:
                lines.append('')
            lines.extend([
                'Available after',
                _highlight(short),
                '',
                _highlight('Exact delay' if kind == 'older'
                           else 'Exact condition'),
                exact,
            ])
    friendly = _friendly_key_path(policy, path)
    if locks:
        lines.append('')
    if friendly is None:
        lines.extend(_format_condition(path['node'], policy))
    else:
        lines.extend(friendly)
    if requires is False:
        lines.append('')
        if any(key_index in policy.owned_key_indexes for key_index in path['keys']):
            lines.append('This Passport is optional.')
        else:
            lines.append('This Passport is not used.')
    elif requires is True and friendly is None:
        lines.extend(['', 'This Passport must sign.'])
    else:
        if friendly is None:
            lines.extend(['', 'Review the conditional branches carefully.'])
    return '\n'.join(lines)


def _most_signatures(node, key_index):
    """Count the most signatures from a key that one way of satisfying node takes.

    Unlike the check at registration, alternatives count one at a time: a review that
    says "1 of 2" already tells that one key can be enough.
    """
    node = _unwrap(node)
    if node.kind in ('pk_k', 'pk_h'):
        return 1 if node.value.index == key_index else 0
    if node.kind in ('multi', 'multi_a'):
        return min(node.value, sum(1 for key in node.args if key.index == key_index))
    counts = [_most_signatures(child, key_index) for child in node.args]
    if node.kind in _OR:
        return max(counts)
    if node.kind == 'thresh':
        return sum(sorted(counts)[-node.value:])
    if node.kind == 'andor':
        return max(counts[0] + counts[1], counts[2])
    return sum(counts)


def _repeated_keys(policy):
    """Return the keys that can sign more than once to spend one way.

    A new registration refuses them, but a P2WSH policy from an earlier release may
    have one.
    """
    paths = policy_paths(policy)
    return [index for index in range(len(policy.keys))
            if any(_most_signatures(path['node'], index) > 1 for path in paths)]


def format_repeated_key_warning(policy):
    """Return the page that warns of a key repeated in a spending path, or None."""
    repeated = _repeated_keys(policy)
    if not repeated:
        return None
    return (
        '{}\n\n'
        '{}\n\n'
        'The same key appears more than once in a spending path, so fewer people may be '
        'needed to spend than this policy suggests.\n\n'
        '{}\n{}'
    ).format(_highlight('Warning'), _escape(policy.name),
             _highlight('Repeated key' if len(repeated) == 1 else 'Repeated keys'),
             '\n'.join(_key_line(policy, index) for index in repeated))


def format_review_pages(policy):
    paths = policy_paths(policy)
    simple = _classify_simple_inheritance(policy, paths)
    kind = 'Simple inheritance' if simple else 'Custom wallet policy'
    overview = (
        '{}\n{}\n\n{}\n\n{}\n\n{}\n{}\n\n{} {}'
    ).format(_highlight('Policy Name'), _escape(policy.name), kind,
             _network_name(policy), _highlight('Script Type'),
             _script_type(policy), _highlight(str(len(paths))),
             'way to spend' if len(paths) == 1 else 'ways to spend')

    pages = [overview]
    warning = format_repeated_key_warning(policy)
    if warning is not None:
        pages.append(warning)
    if simple:
        pages.extend(_simple_path_pages(policy, simple))
    else:
        for path in paths:
            pages.append(_generic_path_page(policy, path))

    if not simple and len(paths) > 1:
        lines = ['This Passport']
        for path in paths:
            role = _passport_role(policy, path)
            if role == 'required':
                role = 'must sign'
            display_role = role[0].upper() + role[1:]
            lines.extend(['', _path_name(path), display_role])
        pages.append('\n'.join(lines))

    pages.append((
        '{}\n\n'
        'Your seed recovers this Passport key, not the policy.\n\n'
        'Keep a separate copy.'
    ).format('Back up this policy'))
    return tuple(pages)


def format_confirmation(policy):
    paths = policy_paths(policy)
    simple = _classify_simple_inheritance(policy, paths)
    if simple:
        _, recovery = simple
        key = policy.keys[recovery['keys'][0]]
        short, _, _ = describe_timelock(*recovery['locks'][0])
        return (
            'Passport can spend by itself with no recovery delay.\n\n'
            '{} {}\ncan spend by itself {} after each coin confirms.'
        ).format(_escape(policy.key_names[recovery['keys'][0]]) or 'Recovery',
                 format_fingerprint(key.fingerprint), short)
    roles = {'required': 0, 'optional': 0, 'not used': 0, 'review details': 0}
    for path in paths:
        role = _passport_role(policy, path)
        roles[role] += 1
    text = _plural(len(paths), 'spending path')
    for role in ('not used', 'optional', 'required'):
        if roles[role]:
            text += '\nPassport {} in {}'.format(role, roles[role])
    if roles['review details']:
        text += '\nReview Passport role in {}'.format(roles['review details'])
    return text


def format_signing_pages(policy, compatible_indexes=None, unusable_indexes=()):
    # For a Taproot input, compatible_indexes holds only the paths Passport signs. When
    # none of them is usable, another path, such as someone else's key path, may still
    # spend the input: only Passport's signatures are unusable, and the page below
    # says so, rather than that the network rejects the transaction.
    pages = () if unusable_indexes and not compatible_indexes else \
        _signing_pages(policy, compatible_indexes)
    if not unusable_indexes:
        # With no usable path at all, that's the only thing to say.
        return pages if compatible_indexes == () else _with_other_paths(policy, pages)
    # Passport still signs a Taproot leaf whose timelocks this transaction can't
    # meet, so the review names those paths too.
    all_paths = policy_paths(policy)
    return _with_other_paths(policy, pages + ((
        'Wallet\n{}\n\n'
        "{} these paths, which this transaction can't use:\n{}\n\n"
        "Its timelocks don't allow them, so the network won't accept these signatures."
    ).format(_escape(policy.name), 'Passport also signs' if compatible_indexes else 'Passport signs',
             '\n'.join(_path_name(all_paths[index]) for index in unusable_indexes)),))


def _with_other_paths(policy, pages):
    """Name on the first page the paths without a key of Passport's.

    Their keys control the wallet, change included, even when this transaction can't use
    them, and the paths that Passport signs don't show that.
    """
    others = [_path_name(path) for path in policy_paths(policy)
              if not any(key in policy.owned_key_indexes for key in path['keys'])]
    if not others:
        return pages
    return ('{}\n\nThis wallet can also be spent without this Passport:\n{}'.format(pages[0], '\n'.join(others)),) + \
        tuple(pages[1:])


def _signing_pages(policy, compatible_indexes):
    all_paths = policy_paths(policy)
    paths = all_paths
    if compatible_indexes is not None:
        filtered = tuple(all_paths[index] for index in compatible_indexes
                         if 0 <= index < len(all_paths))
        if not filtered:
            return (('Wallet\n{}\n\n'
                     "This transaction doesn't meet the timelock on any spending path "
                     'for at least one input. The network will reject it even if you sign it.\n\n'
                     'Rebuild the transaction in your wallet app.')
                    .format(_escape(policy.name)),)
        paths = filtered
    simple = _classify_simple_inheritance(policy, paths)
    owned = policy.keys[policy.owned_key_indexes[0]]
    if simple:
        return ((
            'Signing path\n\n'
            'Wallet\n{}\n\n'
            'Passport is authorizing this transaction with its own key.\n'
            'No recovery delay is required.\n\n'
            'Passport key\n{}\n\n'
            'The recovery key is not being used.'
        ).format(_escape(policy.name), format_fingerprint(owned.fingerprint)),)

    if len(paths) == 1 and policy.owned_key_indexes[0] in paths[0]['keys']:
        friendly = _friendly_key_path(policy, paths[0])
        if friendly is not None:
            return (('\n'.join([
                'Wallet',
                _escape(policy.name),
                '',
                _path_name(paths[0]),
                '',
            ] + friendly)),)

    roles = []
    for path in paths:
        if policy.owned_key_indexes[0] in path['keys']:
            requires = _path_requires_passport(policy, path)
            if requires is True:
                role = 'required'
            elif requires is False:
                role = 'optional'
            else:
                role = 'may be required'
            roles.append('{}: {}'.format(_path_name(path), role))
    summary = (
        'Wallet\n{}\n\n'
        'This Passport will sign:\n{}\n\n'
        'Key: {}\n\n'
        'Your wallet app chooses which valid option completes the transaction.'
    ).format(_escape(policy.name), '\n'.join(roles),
             format_fingerprint(owned.fingerprint))
    conditional_pages = tuple(_generic_path_page(policy, path) for path in paths
                              if path['conditional_locks'] and
                              policy.owned_key_indexes[0] in path['keys'])
    return (summary,) + conditional_pages
