"""v1 → v2 迁移预检与样本盘点（M4）。

边界：
- 只读：dry-run 不写工程文件、不写缓存、不生成 C。
- 只做等价转换：无法证明等价的旧数据进入 blocker，不静默丢弃。
- token 覆盖原模型、源码快照、v1/v2 注册表与迁移器版本，供后续 apply 比对。
"""
from efw_studio.migration.dryrun import MigrationReport, plan_migration
from efw_studio.migration.inventory import scan_inventory

__all__ = ["MigrationReport", "plan_migration", "scan_inventory"]
