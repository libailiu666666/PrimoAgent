"""Causal Credit Ledger：写入和读取均以 feature_as_of 为成熟时间边界。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import hashlib
import json
import math
from pathlib import Path

import pandas as pd

from ..data.contracts import close_time_utc, ensure_utc, open_time_utc, validate_causal_order
from ..experts.signal import EXPERT_IDS, SIGNAL_COLUMNS

LEDGER_VERSION = "causal_credit_ledger_v1"
OUTCOME_VERSION = "next_open_to_hth_close_gross_v1"
TIME_FIELDS = ("feature_as_of", "signal_generated_at", "execution_at", "outcome_end_at",
               "entry_price_available_at", "exit_price_available_at", "outcome_available_at")


def _identity(parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class CreditRecord:
    track: str
    expert_id: str
    symbol: str
    feature_as_of: pd.Timestamp
    signal_generated_at: pd.Timestamp
    signal: int
    signal_version: str
    source_signal_date: str
    evidence_ids: tuple[str, ...]
    regime_at_signal: str
    regime_threshold_version: str
    horizon_trading_days: int
    execution_at: pd.Timestamp
    outcome_end_at: pd.Timestamp
    entry_price: float
    exit_price: float
    entry_price_available_at: pd.Timestamp
    exit_price_available_at: pd.Timestamp
    outcome_available_at: pd.Timestamp
    realized_return: float
    directional_credit: float
    direction_correct: bool | None
    price_snapshot_id: str
    calendar_version: str
    outcome_version: str = OUTCOME_VERSION
    ledger_version: str = LEDGER_VERSION
    prediction_kind: str = "signal_event"

    def __post_init__(self):
        for name in TIME_FIELDS:
            object.__setattr__(self, name, ensure_utc(getattr(self, name)))
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        if self.track not in ("track_a", "track_b") or self.expert_id not in EXPERT_IDS:
            raise ValueError("未知研究轨道或专家")
        if not self.symbol or self.symbol != self.symbol.upper() or not self.signal_version:
            raise ValueError("必须提供规范化标的和信号版本")
        if type(self.signal) is not int or self.signal not in (-1, 0, 1):
            raise ValueError("signal 必须为 -1/0/+1")
        if type(self.horizon_trading_days) is not int or self.horizon_trading_days < 1:
            raise ValueError("horizon 必须为正整数交易日数")
        if self.prediction_kind != "signal_event" or self.ledger_version != LEDGER_VERSION or self.outcome_version != OUTCOME_VERSION:
            raise ValueError("不支持的账本、预测或结果版本")
        if not self.price_snapshot_id or not self.calendar_version:
            raise ValueError("行情和交易日历必须有版本依据")
        validate_causal_order(self.feature_as_of, self.signal_generated_at, self.execution_at)
        if self.feature_as_of != close_time_utc(self.source_signal_date):
            raise ValueError("来源信号日期与特征时点不一致")
        if self.outcome_end_at <= self.execution_at:
            raise ValueError("结果窗口必须在成交后结束")
        if self.entry_price_available_at < self.execution_at or self.exit_price_available_at < self.outcome_end_at:
            raise ValueError("报价不可早于其观测时刻可得")
        required = max(self.outcome_end_at, self.entry_price_available_at, self.exit_price_available_at)
        if self.outcome_available_at != required:
            raise ValueError("outcome_available_at 必须包含全部结果数据的可得延迟")
        values = (self.entry_price, self.exit_price, self.realized_return, self.directional_credit)
        if not all(math.isfinite(v) for v in values) or min(self.entry_price, self.exit_price) <= 0:
            raise ValueError("结果必须使用有限且为正的报价")
        expected_return = self.exit_price / self.entry_price - 1
        if not math.isclose(self.realized_return, expected_return, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("收益与报价不一致")
        if not math.isclose(self.directional_credit, self.signal * expected_return, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("方向 credit 与信号/收益不一致")
        correct = None if self.signal == 0 or expected_return == 0 else self.signal * expected_return > 0
        if self.direction_correct is not correct:
            raise ValueError("中性/零收益不能伪造方向命中标签")

    @property
    def prediction_id(self):
        # 行情版本不属于预测身份；同一预测的标签改写必须被识别为冲突。
        return _identity([self.track, self.expert_id, self.symbol,
                          self.feature_as_of.isoformat(), self.signal_generated_at.isoformat(),
                          self.signal_version, self.prediction_kind])

    @property
    def ledger_id(self):
        return _identity([self.prediction_id, self.horizon_trading_days, self.outcome_version])

    def to_record(self):
        row = asdict(self)
        for name in TIME_FIELDS:
            row[name] = getattr(self, name).isoformat()
        row["evidence_ids"] = list(self.evidence_ids)
        row.update(prediction_id=self.prediction_id, ledger_id=self.ledger_id)
        return row

    @classmethod
    def from_record(cls, row):
        names = {f.name for f in fields(cls)}
        if set(row) != names | {"ledger_id", "prediction_id"}:
            raise ValueError("账本 schema 不一致")
        result = cls(**{key: value for key, value in row.items() if key in names})
        if result.ledger_id != row["ledger_id"] or result.prediction_id != row["prediction_id"]:
            raise ValueError("账本身份不一致")
        return result


LEDGER_COLUMNS = list(CreditRecord.__dataclass_fields__) + ["prediction_id", "ledger_id"]


class CausalCreditLedger:
    """单写入者 append-only JSONL；公开历史接口强制要求当前 feature_as_of。"""

    def __init__(self, path):
        self.path = Path(path)

    def _read(self):
        if not self.path.exists():
            return {}
        records = {}
        with self.path.open(encoding="utf-8") as stream:
            for line in stream:
                record = CreditRecord.from_record(json.loads(line))
                if record.ledger_id in records:
                    raise ValueError("账本存在重复身份")
                records[record.ledger_id] = record
        return records

    def append(self, records, *, feature_as_of):
        cut = ensure_utc(feature_as_of)
        existing = self._read()
        pending = {}
        skipped = 0
        # 整批验证后再写；一条未成熟/冲突记录也不允许造成部分提交。
        for record in records:
            if not isinstance(record, CreditRecord):
                raise TypeError("只能写入已验证的 CreditRecord")
            if record.outcome_available_at > cut:
                raise ValueError("未成熟结果不得入账")
            previous = pending.get(record.ledger_id) or existing.get(record.ledger_id)
            if previous is not None:
                if previous.to_record() != record.to_record():
                    raise ValueError("拒绝改写同一预测的已有结果或行情版本")
                skipped += 1
            else:
                pending[record.ledger_id] = record
        if pending:
            payload = "".join(json.dumps(r.to_record(), ensure_ascii=False, allow_nan=False) + "\n"
                              for r in pending.values())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
        return {"appended": len(pending), "skipped": skipped}

    def history(self, *, feature_as_of, track, expert_id=None, symbol=None, signal_version=None,
                horizon_trading_days=5, prediction_start=None, prediction_end=None,
                outcome_before=None):
        """先裁剪成熟时间再返回；跨分区训练可用 outcome_before 额外设置严格上界。"""
        cut = ensure_utc(feature_as_of)
        if track not in ("track_a", "track_b"):
            raise ValueError("历史查询必须指定合法 Track，禁止混轨聚合")
        start = ensure_utc(prediction_start) if prediction_start is not None else None
        end = ensure_utc(prediction_end) if prediction_end is not None else None
        boundary = ensure_utc(outcome_before) if outcome_before is not None else None
        if start is not None and end is not None and start >= end:
            raise ValueError("预测分区必须是非空半开区间")
        rows = []
        for record in self._read().values():
            if record.outcome_available_at > cut:
                continue
            if boundary is not None and record.outcome_available_at >= boundary:
                continue
            if record.track != track or record.horizon_trading_days != horizon_trading_days:
                continue
            if expert_id is not None and record.expert_id != expert_id:
                continue
            if symbol is not None and record.symbol != symbol.upper():
                continue
            if signal_version is not None and record.signal_version != signal_version:
                continue
            if start is not None and record.feature_as_of < start:
                continue
            if end is not None and record.feature_as_of >= end:
                continue
            rows.append(record.to_record())
        frame = pd.DataFrame(rows, columns=LEDGER_COLUMNS)
        for name in TIME_FIELDS:
            frame[name] = pd.to_datetime(frame[name], utc=True)
        return frame.sort_values(["outcome_available_at", "ledger_id"]).reset_index(drop=True)


def build_mature_records(events, trading_calendar, prices, *, feature_as_of, track,
                         price_snapshot_id, horizon_trading_days=5):
    """固定 T+1 开盘至第 h 个持有交易日收盘；不会填补价格或移动结果期限。

    prices 为 symbol -> 日期索引 DataFrame，必须包含 open/close/available_at。
    available_at 是该行情观测的可得时刻，不能以本次回溯运行时刻冒充。
    """
    cut = ensure_utc(feature_as_of)
    if track not in ("track_a", "track_b"):
        raise ValueError("未知 Track")
    if type(horizon_trading_days) is not int or horizon_trading_days < 1:
        raise ValueError("horizon 必须为正整数")
    if not set(SIGNAL_COLUMNS).issubset(events.columns) or "state_version" in events.columns:
        raise ValueError("只能以独立 ExpertSignal 事件建账，不接受沿用状态")
    dates = [pd.Timestamp(d) for d in trading_calendar]
    if any(d.tzinfo is not None or d != d.normalize() for d in dates) or dates != sorted(set(dates)):
        raise ValueError("必须提供升序、唯一、无时区的真实交易日期")
    indices = {d: i for i, d in enumerate(dates)}
    calendar_version = _identity([d.date().isoformat() for d in dates])
    if events.duplicated(["expert_id", "symbol", "date"]).any():
        raise ValueError("独立信号事件重复或混合版本")
    stats = dict(candidates=len(events), unavailable=0, immature=0, missing_price=0, matured=0)
    bars = {}
    for symbol, frame in prices.items():
        if not {"open", "close", "available_at"}.issubset(frame.columns) or not frame.index.is_unique:
            raise ValueError("行情必须提供唯一日期与 available_at")
        bars[symbol] = frame.to_dict("index")
    records = []
    for event in events.to_dict("records"):
        if not isinstance(event["available"], bool):
            raise ValueError("available 必须为布尔值")
        if not event["available"]:
            if event["signal"] != 0:
                raise ValueError("不可用专家不能携带方向")
            stats["unavailable"] += 1
            continue
        d = pd.Timestamp(event["date"])
        if d not in indices:
            raise ValueError("信号日期不在冻结交易日历中")
        feature = ensure_utc(event["feature_as_of"])
        generated = ensure_utc(event["signal_generated_at"])
        if feature != close_time_utc(d):
            raise ValueError("信号必须遵循冻结 T 收盘特征时点")
        if generated < feature:
            raise ValueError("信号不能早于特征时点")
        i = indices[d]
        if i + horizon_trading_days >= len(dates):
            stats["immature"] += 1
            continue
        entry_date, exit_date = dates[i + 1], dates[i + horizon_trading_days]
        execution, outcome_end = open_time_utc(entry_date), close_time_utc(exit_date)
        validate_causal_order(feature, generated, execution)
        if outcome_end > cut:
            stats["immature"] += 1
            continue
        entry = bars.get(event["symbol"], {}).get(entry_date)
        exit_bar = bars.get(event["symbol"], {}).get(exit_date)
        if entry is None or exit_bar is None:
            stats["missing_price"] += 1
            continue
        entry_known, exit_known = ensure_utc(entry["available_at"]), ensure_utc(exit_bar["available_at"])
        if entry_known < execution or exit_known < outcome_end:
            raise ValueError("日行情可得时点早于对应观测")
        available_at = max(outcome_end, entry_known, exit_known)
        if available_at > cut:
            stats["immature"] += 1
            continue
        entry_price, exit_price = float(entry["open"]), float(exit_bar["close"])
        if not all(math.isfinite(x) and x > 0 for x in (entry_price, exit_price)):
            stats["missing_price"] += 1
            continue
        realized = exit_price / entry_price - 1
        signal = event["signal"]
        record = CreditRecord(
            track=track, expert_id=event["expert_id"], symbol=event["symbol"],
            feature_as_of=feature, signal_generated_at=generated, signal=signal,
            signal_version=event["signal_version"], source_signal_date=d.date().isoformat(),
            evidence_ids=tuple(event["evidence_ids"]), regime_at_signal=event["regime_at_signal"],
            regime_threshold_version=event["regime_threshold_version"],
            horizon_trading_days=horizon_trading_days, execution_at=execution, outcome_end_at=outcome_end,
            entry_price=entry_price, exit_price=exit_price, entry_price_available_at=entry_known,
            exit_price_available_at=exit_known, outcome_available_at=available_at,
            realized_return=realized, directional_credit=signal * realized,
            direction_correct=None if signal == 0 or realized == 0 else signal * realized > 0,
            price_snapshot_id=price_snapshot_id, calendar_version=calendar_version)
        records.append(record)
        stats["matured"] += 1
    return records, stats
