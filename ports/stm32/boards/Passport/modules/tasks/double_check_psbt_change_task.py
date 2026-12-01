# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# double_check_psbt_change_task.py - Iterate through the PSBT and double check the change details


async def double_check_psbt_change_task(on_done, psbt):
    import stash
    from utils import swab32, keypath_to_str
    from errors import Error
    from exceptions import CHANGE_ADDRESS_NOT_OURS

    with stash.SensitiveValues() as sv:
        # Double check the change outputs are right. This is slow, but critical because
        # it detects bad actors, not bugs or mistakes.
        # - equivalent check already done for p2sh outputs when we re-built the redeem script.
        change_outs = [n for n, o in enumerate(psbt.outputs) if o.is_change]
        if change_outs:

            for count, out_idx in enumerate(change_outs):
                # only expecting single case, but be general

                oup = psbt.outputs[out_idx]

                good = 0
                if oup.change_key:
                    # A single-key output: derive exactly the key validation matched to
                    # the output script. A 32-byte key is Taproot's x-only form.
                    taproot = len(oup.change_key) == 32
                    if taproot:
                        subpath, _ = oup.tap_subpaths[oup.change_key]
                    else:
                        subpath = oup.subpaths[oup.change_key]
                    pubkey = sv.derive_path(keypath_to_str(subpath)).public_key()
                    if (pubkey[1:] if taproot else pubkey) == oup.change_key:
                        good += 1
                else:
                    # Multisig or a wallet policy: derive each of our keys in the
                    # output's derivations. Under a Taproot policy, change is always
                    # one of its own addresses, whose keys are x-only.
                    policy = psbt.active_policy
                    taproot = policy is not None and policy.context == 'tr'
                    if taproot:
                        entries = [(pubkey, subpath)
                                   for pubkey, (subpath, _) in (oup.tap_subpaths or {}).items()]
                    else:
                        entries = (oup.subpaths or {}).items()
                    for pubkey, subpath in entries:
                        if subpath[0] != psbt.my_xfp and subpath[0] != swab32(psbt.my_xfp):
                            continue

                        # Derive actual pubkey from private
                        skp = keypath_to_str(subpath)
                        node = sv.derive_path(skp)

                        # check the pubkey of this BIP32 node
                        derived = node.public_key()
                        if (derived[1:] if taproot else derived) == pubkey:
                            good += 1

                if not good:
                    # print('double_check_psbt_change_task() Fraudulent Change Error')
                    await on_done(CHANGE_ADDRESS_NOT_OURS, Error.PSBT_FRAUDULENT_CHANGE_ERROR)
                    return

    # print('double_check_psbt_change_task() OK')
    await on_done(None, None)
