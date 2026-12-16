"""实机工程编号查询必须排除运行程序发生变化的结果。"""

import pytest

from plc_manager.vendor.version_read import stable_project_name


def test_stable_project():
    name = "FTOHT-C-V1.00-MLCR-[20261209]说明"
    stages = []
    assert stable_project_name(lambda: {"state": "run"}, lambda: name, stages.append) == name
    assert stages == ["读取运行工程编号", "复核应用状态"]


@pytest.mark.parametrize(
    "states,names,error",
    [
        (["run"], [""], "未返回"),
        (["run"], ["A", "B"], "不一致"),
        (["run", "stop"], ["A", "A"], "发生变化"),
        ([{"code_guid": "a"}, {"code_guid": "b"}], ["A", "A"], "发生变化"),
    ],
)
def test_unstable_project(states, names, error):
    with pytest.raises(ValueError, match=error):
        stable_project_name(iter(states).__next__, iter(names).__next__, lambda stage: None)
