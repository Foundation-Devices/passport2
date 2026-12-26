# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later


async def _change_policies(on_done, change):
    from common import settings
    from errors import Error
    from ext_settings import SettingsOutOfSpace
    from wallet_policy import POLICY_STORAGE_KEY, WalletPolicyRegistry

    original = list(settings.get(POLICY_STORAGE_KEY, []))
    try:
        change(WalletPolicyRegistry(settings))
        settings.save()
    except BaseException as exc:
        try:
            settings.set(POLICY_STORAGE_KEY, original)
            settings.save()
        except BaseException:
            pass
        error = Error.USER_SETTINGS_FULL if isinstance(exc, SettingsOutOfSpace) else Error.USER_SETTINGS_SAVE_FAILED
        await on_done(error)
        return
    await on_done(None)


async def save_wallet_policy_task(on_done, policy):
    await _change_policies(on_done, lambda registry: registry.save(policy))


def _delete(registry, registration_id):
    if registry.find(registration_id)[0] is None:
        raise ValueError('Wallet policy not found')
    registry.delete(registration_id)


async def delete_wallet_policy_task(on_done, registration_id):
    await _change_policies(on_done, lambda registry: _delete(registry, registration_id))


async def rename_wallet_policy_task(on_done, registration_id, name):
    await _change_policies(on_done, lambda registry: registry.rename(registration_id, name))


async def rename_wallet_policy_keys_task(on_done, registration_id, names):
    await _change_policies(on_done, lambda registry: registry.rename_keys(registration_id, names))


async def approve_wallet_policy_task(on_done, policy):
    await _change_policies(on_done, lambda registry: registry.approve(policy))
