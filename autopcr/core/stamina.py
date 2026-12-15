from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from .apiclient import ApiException, NetworkException, apiclient
from ..db.database import db
from ..model.common import InventoryInfo, RoomUserItem, UserMissionInfo
from ..model.enums import eMissionStatusType
from ..model.error import AbortError
from ..model.responses import MissionIndexResponse

if TYPE_CHECKING:
    from .pcrclient import pcrclient


def _mission_stamina(mission: UserMissionInfo, level: int) -> int | None:
    data = db.daily_mission_data.get(mission.mission_id)
    if data is None:
        return None
    now = apiclient.datetime
    level = mission.team_level or level
    rewards = [
        r for r in db.mission_rewards.get(data.mission_reward_id, ())
        if r.lv_from <= level and (r.lv_to <= 0 or level <= r.lv_to)
        and db.parse_time(r.start_time) <= now <= db.parse_time(r.end_time)
    ]
    if not rewards:
        return None
    return sum(r.reward_num for r in rewards if db.is_stamina_type(r.reward_type))


def _daily_rewards(index: MissionIndexResponse, level: int) -> dict[tuple[int, int], int | None]:
    rewards = {
        (m.mission_id, 0): _mission_stamina(m, level)
        for m in index.missions or ()
        if m.mission_status == eMissionStatusType.EnableReceive and db.is_daily_mission(m.mission_id)
    }
    for pack in index.season_pack or ():
        if pack.received or not db.is_daily_mission(pack.mission_id):
            continue
        rewards[pack.mission_id, pack.buy_id or 0] = sum(
            r.reward_count for r in pack.rewards if db.is_stamina_type(r.reward_type)
        ) if pack.rewards else None
    return rewards


def _room_rewards(items: list[RoomUserItem]) -> dict[int, int | None]:
    rewards = {}
    for item in items:
        if not item.item_count:
            continue
        reward = db.room_rewards.get((item.room_item_id, item.room_item_level))
        if reward is None or not item.serial_id:
            rewards[item.serial_id] = None
        else:
            rewards[item.serial_id] = item.item_count if db.is_stamina_type(reward.reward_type) else 0
    return rewards


def _space(client: pcrclient) -> int:
    data = client.data
    if data.stamina_full_recovery_time and data.settings and data.settings.quest and data.settings.quest.recovery_time:
        data.update_stamina_recover()
    return max(0, db.team_info[data.team_level].max_stamina - data.stamina)


@dataclass
class StaminaPlan:
    """仅记录本轮已启用模块暂缓领取的体力。"""
    smart: bool
    exclude_room: bool
    missions: dict[tuple[int, int], int] = field(default_factory=dict)
    furniture: dict[int, int] = field(default_factory=dict)
    refill_log: list[str] = field(default_factory=list)
    uncertain: bool = False

    async def _claim(self, amount: int, receive: Callable, *args):
        # 未确认到账时，不能用旧体力继续领或买体力。
        if amount and self.uncertain:
            raise AbortError("体力状态未确认，本轮暂停补体")
        try:
            resp = await receive(*args)
        except (ApiException, NetworkException):
            if amount:
                self.uncertain = True
            raise
        if amount and (not resp.stamina_info or resp.stamina_info.user_stamina is None):
            self.uncertain = True
            raise AbortError("领取后未返回体力，本轮暂停补体")
        return resp

    async def collect_daily(self, client: pcrclient, index: MissionIndexResponse,
                            log: Callable[[str], None]) -> list[InventoryInfo]:
        self.missions.clear()
        amounts = _daily_rewards(index, client.data.team_level)
        if amounts and None not in amounts.values():
            total = sum(amounts.values())
            if total <= _space(client):
                return (await self._claim(total, client.mission_receive, 1)).rewards or []

        rewards = []
        for key, amount in amounts.items():
            if amount is None:
                log(f"无法确认每日任务 {key[0]} 的奖励，暂不领取")
            elif amount and amount > _space(client):
                self.missions[key] = amount
                log(f"暂缓领取每日任务 {key[0]} 的 {amount} 体力")
            else:
                resp = await self._claim(amount, client.mission_receive, 1, *key)
                rewards.extend(resp.rewards or [])
        return rewards

    async def collect_room(self, client: pcrclient, items: list[RoomUserItem],
                           log: Callable[[str], None]) -> list[InventoryInfo]:
        self.furniture.clear()
        amounts = _room_rewards(items)
        if amounts and not self.exclude_room and None not in amounts.values():
            total = sum(amounts.values())
            if total <= _space(client):
                return (await self._claim(total, client.room_accept_all)).reward_list or []

        rewards = []
        for serial_id, amount in amounts.items():
            if amount is None:
                log(f"无法确认家具 {serial_id} 的产物，暂不领取")
            elif amount and self.exclude_room:
                continue
            elif amount and amount > _space(client):
                self.furniture[serial_id] = amount
            else:
                resp = await self._claim(amount, client.room_accept, serial_id)
                rewards.extend(resp.reward_list or [])
        if self.exclude_room and any(amounts.values()):
            log("定时任务已排除家园体力")
        if self.furniture:
            log(f"暂缓领取 {len(self.furniture)} 件家具的 {sum(self.furniture.values())} 体力")
        return rewards

    async def refill(self, client: pcrclient, required: int):
        if self.uncertain:
            raise AbortError("体力状态未确认，本轮暂停补体")
        for pending in (self.missions, self.furniture):
            # 仅在空位足够时刷新该来源，排除已领取的奖励并重算家具产量。
            if not pending or min(pending.values()) > _space(client):
                continue
            if client.data.stamina >= required:
                return
            daily = pending is self.missions
            if daily:
                index = await client.mission_index()
                current = _daily_rewards(index, client.data.team_level)
            else:
                room = await client.room_start()
                current = _room_rewards(room.user_room_item_list or [])
            for key in list(pending):
                amount = current.get(key)
                if not amount:
                    del pending[key]
                    continue
                pending[key] = amount
                space = _space(client)
                if client.data.stamina >= required:
                    return
                if amount > space:
                    continue
                before = client.data.stamina
                if daily:
                    await self._claim(amount, client.mission_receive, 1, *key)
                else:
                    await self._claim(amount, client.room_accept, key)
                del pending[key]
                source = "每日任务" if daily else "家园"
                self.refill_log.append(f"补领{source}体力 {client.data.stamina - before}")
