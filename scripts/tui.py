#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Compatibility shim: the implementation lives in univention_domain_join.tui."""

import sys

from univention_domain_join.tui import main

if __name__ == '__main__':
    sys.exit(main())
