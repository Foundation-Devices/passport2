# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# search_for_address_task.py - Task to search a given range of addresses to see if we find a match


async def search_for_address_task(
        on_done,
        path,
        start_address_idx,
        address,
        addr_type,
        multisig_wallet,
        is_change,
        max_to_check,
        reverse,
        wallet_policy=None):

    import stash
    from errors import Error
    from uasyncio import sleep_ms

    try:
        if wallet_policy:
            import chains
            chain = chains.current_chain()
            indexes = range(start_address_idx, start_address_idx + max_to_check)
            if reverse:
                indexes = reversed(indexes)
            for curr_idx in indexes:
                derived = wallet_policy.derive(1 if is_change else 0, curr_idx, chain)
                if derived.address == address:
                    await on_done(curr_idx, wallet_policy.name, None)
                    return
                await sleep_ms(1)
        elif multisig_wallet:
            # NOTE: Can't easily reverse order here, so this is slightly less efficient
            for (curr_idx, paths, curr_address, script) in multisig_wallet.yield_addresses(
                start_address_idx,
                max_to_check,
                    change_idx=1 if is_change else 0):
                # print('Multisig: curr_idx={}: paths={} curr_address = {}'.format(curr_idx, paths, curr_address))

                if curr_address == address:
                    # NOTE: Paths are the full paths of the addresses of each signer
                    await on_done(curr_idx, paths, None)
                    return
                await sleep_ms(1)

        else:
            from utils import public_chain_node

            r = range(start_address_idx, start_address_idx + max_to_check)
            if reverse:
                r = reversed(r)

            # Each address is one public derivation below the chain's node, instead of a
            # derivation from the master key: faster, and no private key per address.
            # Only that node needs the seed, so the seed and the private nodes are wiped
            # before the search starts.
            with stash.SensitiveValues() as sv:
                chain_node = public_chain_node(sv, path, is_change)
                chain = sv.chain
            for curr_idx in r:
                node = chain_node.clone()
                node.derive(curr_idx, True)
                curr_address = chain.address(node, addr_type)
                if curr_address == address:
                    addr_path = '{}/{}/{}'.format(path, is_change, curr_idx)  # Zero for non-change address
                    await on_done(curr_idx, addr_path, None)
                    return
                await sleep_ms(1)

        await on_done(-1, None, Error.ADDRESS_NOT_FOUND)
    except Exception as e:
        # print('EXCEPTION: e={}'.format(e))
        # Any address handling exceptions result in no address found
        await on_done(-1, None, Error.ADDRESS_NOT_FOUND)
