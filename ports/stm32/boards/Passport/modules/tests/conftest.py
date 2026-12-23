# SPDX-FileCopyrightText: © 2021 Foundation Devices, Inc. <hello@foundation.xyz>
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Pytest configuration.


def pytest_addoption(parser):
    parser.addoption("--simulatordir", action="store", default="Simulator root directory")
    parser.addoption("--screen", choices=("color", "mono"), default="color",
                     help="The screen the simulator was built for")


def pytest_configure(config):
    config.addinivalue_line("markers", "both_screens: checks a layout that differs between color and mono")


def pytest_generate_tests(metafunc):
    # This is called for every test. Only get/set command line arguments
    # if the argument is specified in the list of test "fixturenames".
    option_value = metafunc.config.option.simulatordir
    if 'simulatordir' in metafunc.fixturenames and option_value is not None:
        metafunc.parametrize("simulatordir", [option_value])
