# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# initial_seed_setup_flow.py - Menu to let user choose seed setup method

import lvgl as lv
from flows import Flow

# Kept in the settings while a new or imported seed's flow runs. A restart can stop that flow
# after it saved the seed and before its first backup, so a saved seed alone doesn't end setup.
UNFINISHED_SEED_FLOW = 'unfinished_seed_flow'
NEW_SEED = 'new'
IMPORTED_SEED = 'imported'


class InitialSeedSetupFlow(Flow):
    def __init__(self, allow_backtrack=True):
        super().__init__(initial_state=self.show_intro, name='InitialSeedSetupFlow')
        self.statusbar = {'title': 'CREATE SEED', 'icon': 'ICON_SEED'}
        self.allow_backtrack = allow_backtrack
        self.restored_backup = False

    async def show_intro(self):
        from pages import InfoPage
        from utils import has_seed
        from common import settings
        import microns

        if has_seed():
            if settings.get(UNFINISHED_SEED_FLOW) is None:
                self.set_result(True)
            else:
                self.goto(self.finish_seed_flow, save_curr=False)
            return

        if self.allow_backtrack:
            left_micron = microns.Back
        else:
            left_micron = None

        result = await InfoPage(
            icon=lv.LARGE_ICON_SEED,
            text='Next, let\'s create or import a wallet seed.',
            left_micron=left_micron, right_micron=microns.Forward).show()
        if result:
            self.goto(self.show_seed_setup_menu)
        else:
            self.set_result(None)

    async def show_seed_setup_menu(self):
        from pages import ChooserPage
        from flows import NewSeedFlow, RestoreSeedFlow, RestoreBackupFlow
        from common import settings
        import microns

        options = [{'label': 'Create New Seed',
                    'value': lambda: NewSeedFlow(full_backup=True)},
                   {'label': 'Import Seed', 'value': lambda: RestoreSeedFlow(full_backup=True)},
                   {'label': 'Restore Backup', 'value': lambda: RestoreBackupFlow(full_backup=True)}]

        flow = await ChooserPage(
            text=None,
            icon=lv.LARGE_ICON_SEED,
            options=options,
            left_micron=microns.Back).show()
        if flow is None:
            self.back()
            return

        seed_flow = flow()
        restoring_backup = isinstance(seed_flow, RestoreBackupFlow)
        if not restoring_backup:
            settings.set(UNFINISHED_SEED_FLOW, NEW_SEED if isinstance(seed_flow, NewSeedFlow) else IMPORTED_SEED)
        result = await seed_flow.run()
        if not restoring_backup:
            settings.remove(UNFINISHED_SEED_FLOW)
        if not result:
            return
        else:
            self.restored_backup = restoring_backup
            self.set_result(True)

    async def finish_seed_flow(self):
        from flows import BackupFlow, NewSeedFlow
        from common import settings
        import microns

        # Offer the backup again, and a new seed's words after it
        if settings.get(UNFINISHED_SEED_FLOW) == NEW_SEED:
            await NewSeedFlow(full_backup=True, seed_saved=True).run()
        else:
            await BackupFlow(initial_backup=True, left_micron=microns.Cancel).run()
        settings.remove(UNFINISHED_SEED_FLOW)
        self.set_result(True)
