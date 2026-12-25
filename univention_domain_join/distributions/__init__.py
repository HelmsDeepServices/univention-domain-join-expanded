#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Interface implemented by each distribution family."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from univention_domain_join.context import JoinContext


class AbstractJoiner(object):
    family = ''

    def check_if_join_is_possible_without_problems(self, context: 'JoinContext') -> None:
        raise NotImplementedError()

    def create_backup_of_config_files(self, context: 'JoinContext') -> None:
        raise NotImplementedError()

    def join_domain(self, context: 'JoinContext') -> int:
        raise NotImplementedError()

    def snapshot_state(self, context: 'JoinContext', result: str) -> None:
        raise NotImplementedError()
