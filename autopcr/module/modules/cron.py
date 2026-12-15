from ..modulebase import *
from ..config import *
from ...core.pcrclient import pcrclient
from ...model.error import *
from ...model.enums import *
from ...db.database import db

class CronModule(Module):
    def get_cron_time(self) -> str: ...

    async def is_cron_condition(self) -> bool: ...

    async def is_cron_time(self, nhour: int, nminute: int) -> bool:
        time_args = self.get_cron_time().split(":")
        hour, minute = time_args[0], time_args[1]
        return nhour == int(hour) and nminute == int(minute)

    async def update_client(self, client: pcrclient):
        client.set_cron_run()

    async def is_cron_run(self, hour: int, minute: int) -> bool:
        enable: bool = self.get_config(self.key)
        if enable and await self.is_cron_time(hour, minute) and await self.is_cron_condition():
            return True
        else:
            return False

class NormalCronModule(CronModule):
    def get_cron_time(self) -> str:
        return self.get_config(f"time_{self.key}")

    async def is_cron_condition(self) -> bool:
        return not db.is_clan_battle_time() or self.get_config(f"clanbattle_run_{self.key}")

    async def update_client(self, client: pcrclient):
        await super().update_client(client)
        excluded = self.get_config(f"module_exclude_type_{self.key}")
        client.set_stamina_options(self.get_config(f"smart_stamina_{self.key}"), "家园" in excluded)
        if "体力获取" in excluded:
            client.set_stamina_get_not_run()
        if "体力消耗" in excluded:
            client.set_stamina_consume_not_run()


def _normal_cron(cls):
    key = cls.__name__
    cls = timetype(f"time_{key}", "执行时间", "00:00")(cls)
    cls = booltype(f"smart_stamina_{key}", "智能防溢出", False)(cls)
    cls = booltype(f"clanbattle_run_{key}", "会战期间执行", False)(cls)
    cls = multichoice(f"module_exclude_type_{key}", "不执行日常模块", [], ["体力获取", "体力消耗", "家园"])(cls)
    cls = description('排除「家园」只跳过家具体力。智能防溢出按自然恢复上限领取每日任务和家园体力，扫荡缺体时优先补领。')(cls)
    return notrunnable(default(False)(cls))


@_normal_cron
@name("定时任务1")
class cron1(NormalCronModule):
    pass


@_normal_cron
@name("定时任务2")
class cron2(NormalCronModule):
    pass


@_normal_cron
@name("定时任务3")
class cron3(NormalCronModule):
    pass


@_normal_cron
@name("定时任务4")
class cron4(NormalCronModule):
    pass

@conditional_execution2('run_condition_cron5', [], desc='执行庆典', check=False)
@timetype("time_cron5", "执行时间", "00:00")
@description('该定时任务不执行体力消耗的操作')
@name("特别定时任务1")
@default(False)
@notrunnable
class cron5(CronModule):
    def get_cron_time(self) -> str:
        return self.get_config("time_cron5")

    async def is_cron_condition(self) -> bool:
        condition = self.get_config_instance("run_condition_cron5")
        ok, _ = await condition.do_check()
        return ok

    async def update_client(self, client: pcrclient):
        await super().update_client(client)
        client.set_stamina_consume_not_run()

@conditional_execution2('run_condition_cron6', [], desc='执行庆典', check=False)
@timetype("time_cron6", "执行时间", "00:00")
@description('该定时任务不执行体力获取的操作')
@name("特别定时任务2")
@default(False)
@notrunnable
class cron6(CronModule):
    def get_cron_time(self) -> str:
        return self.get_config("time_cron6")

    async def is_cron_condition(self) -> bool:
        condition = self.get_config_instance("run_condition_cron6")
        ok, _ = await condition.do_check()
        return ok

    async def update_client(self, client: pcrclient):
        await super().update_client(client)
        client.set_stamina_get_not_run()
