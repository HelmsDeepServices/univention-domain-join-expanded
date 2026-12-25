#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Process exit codes shared by the CLI and its wrappers."""

OK = 0
ERROR = 1
USAGE = 2
REQUIRES_DC = 3

EXIT_DESCRIPTIONS = {
    OK: 'success',
    ERROR: 'error',
    USAGE: 'usage error',
    REQUIRES_DC: 'an interactive run with domain administrator credentials is required',
}
