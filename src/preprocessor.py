"""
数据预处理模块

负责清洗、转换原始工时数据
"""
import pandas as pd
import re
from datetime import datetime, date, timedelta
from typing import Dict, List, Optional, Tuple
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import get_employees_config
from src.holiday_helper import HolidayHelper, get_helper as get_holiday_helper


def preprocess_data(
    df: pd.DataFrame,
    reference_date: Optional[date] = None
) -> Tuple[pd.DataFrame, Dict]:
    """
    预处理工时数据
    
    Parameters
    ----------
    df : pd.DataFrame
        原始数据
    reference_date : date, optional
        参考日期（用于判断"本周"/"下周"），默认为今天
    
    Returns
    -------
    Tuple[pd.DataFrame, Dict]
        (处理后的数据, 元信息)
    """
    df = df.copy()
    
    # 1. 日期处理
    df['日期'] = pd.to_datetime(df['日期'])
    df['日期_date'] = df['日期'].dt.date
    
    # 2. 成员名称标准化
    df = _standardize_member_names(df)

    # 2.5 剔除「未知/空」成员行（Notion 账号被删后名字丢失的离职成员等）
    df = _filter_unidentified_members(df)

    # 3. 项目名称清理
    df = _clean_project_names(df)
    
    # 4. 添加周期信息
    if reference_date is None:
        reference_date = date.today()
    df = _add_period_info(df, reference_date)

    # 4.5 剔除已离职成员（离职生效周及之后整周不出现）
    df = _filter_departed_members(df, reference_date)

    # 5. 添加员工配置信息
    df = _add_employee_info(df)

    # 6. 研发项目剥离：配置了 rd_split_from 的成员，其研发项目工时移出部门统计
    df, rd_df = _split_rd_rows(df)

    # 生成元信息
    meta = {
        'reference_date': reference_date,
        'date_range': (df['日期_date'].min(), df['日期_date'].max()),
        'total_records': len(df),
        'unique_members': df['成员_中文'].nunique(),
        'unique_projects': df['项目名称_清理'].nunique(),
        # 被剥离的研发项目工时行（列结构与 df 相同），供周报/前端/AI 单独展示
        'rd_df': rd_df,
    }
    
    return df, meta


def _standardize_member_names(df: pd.DataFrame) -> pd.DataFrame:
    """标准化成员名称，添加中文名"""
    config = get_employees_config()
    
    # 创建英文名 -> 中文名的映射
    name_mapping = {}
    for emp in config.get('employees', []):
        name_en = emp.get('name_en', '').lower().strip()
        name_cn = emp.get('name_cn', emp.get('name_en', ''))
        name_mapping[name_en] = name_cn
    
    def get_cn_name(name: str) -> str:
        """获取中文名"""
        if pd.isna(name):
            return "未知"
        name_lower = name.lower().strip()
        return name_mapping.get(name_lower, name)
    
    df['成员_中文'] = df['成员'].apply(get_cn_name)
    df['成员_原始'] = df['成员']
    
    return df


def _filter_unidentified_members(df: pd.DataFrame) -> pd.DataFrame:
    """剔除「成员」无法识别的工时行，并打印告警。

    「未知」/空成员只可能来自两种情况，均非合法的具名员工：
      1. 员工离职后 Notion 账号被删除，其历史工时行的 person 字段变成
         name=null（→「未知」）或 people 空数组（→ "" / CSV 往返后 NaN）；
      2. Notion 里漏填成员。

    ⚠️ 这是 offboard_date 名字匹配的兜底：账号删除恰好抹掉了过滤所依赖的
    名字，按名字匹配的 _filter_departed_members 此时漏剔，会冒出一个幻影
    「未知 / 按需」成员（计入工时、可能误标超负荷/偏低）。

    未在 yaml 映射的真实人名会被 _standardize_member_names 原样透传（不会
    变「未知」），因此整行丢弃对正常成员无副作用。
    """
    name = df['成员_中文']
    bad_mask = name.isna() | name.astype(str).str.strip().isin(['', '未知'])

    if bad_mask.any():
        dropped = df[bad_mask]
        hours = dropped['工时 h'].sum() if '工时 h' in dropped.columns else 0
        print(
            f"⚠️  剔除 {len(dropped)} 行无法识别成员的工时（合计 {hours:g}h）"
            f"——通常是离职员工 Notion 账号已删除导致名字丢失，已从分析中排除。"
        )

    return df[~bad_mask].copy()


def _clean_project_names(df: pd.DataFrame) -> pd.DataFrame:
    """清理项目名称，去除 Notion 链接"""
    
    def clean_name(name: str) -> str:
        if pd.isna(name):
            return "未分类"
        # 去除 Notion 链接部分
        # 格式：项目名称 (https://www.notion.so/xxx)
        cleaned = re.sub(r'\s*\(https?://[^\)]+\)', '', str(name))
        return cleaned.strip() or "未分类"
    
    # 处理项目名称字段（可能叫不同的名字）
    project_col = None
    for col in ['MIH Projects 项目库', '项目名称', '项目']:
        if col in df.columns:
            project_col = col
            break
    
    if project_col:
        df['项目名称_清理'] = df[project_col].apply(clean_name)
    else:
        df['项目名称_清理'] = "未分类"
    
    return df


def _add_period_info(df: pd.DataFrame, reference_date: date) -> pd.DataFrame:
    """添加周期信息（本周/下周/往期）"""
    helper = HolidayHelper()
    
    # 获取参考日期的周信息
    ref_info = helper.get_date_week_info(reference_date)
    current_week = ref_info['week_num']
    current_year = ref_info['year']
    
    def get_period(row_date: date) -> str:
        """判断周期类型"""
        info = helper.get_date_week_info(row_date)
        
        if info['year'] == current_year:
            if info['week_num'] == current_week:
                return "本周"
            elif info['week_num'] == current_week + 1:
                return "下周"
            elif info['week_num'] < current_week:
                return "往期"
            else:
                return "未来"
        elif info['year'] < current_year:
            return "往期"
        else:
            return "未来"
    
    df['周期类型'] = df['日期_date'].apply(get_period)
    
    # 添加 ISO 周信息
    df['ISO年'] = df['日期_date'].apply(lambda d: d.isocalendar()[0])
    df['ISO周'] = df['日期_date'].apply(lambda d: d.isocalendar()[1])
    df['星期'] = df['日期_date'].apply(
        lambda d: ['周一', '周二', '周三', '周四', '周五', '周六', '周日'][d.weekday()]
    )
    
    return df


def _filter_departed_members(df: pd.DataFrame, reference_date: date) -> pd.DataFrame:
    """剔除已离职成员的全部工时行。

    判定按「报告周」粒度而非按行日期：只要成员的 offboard_date 落在
    reference_date 所属 ISO 周（含）或更早，就把该成员在本 DataFrame 里的
    全部行剔除——即离职生效周及之后整周不出现（含其离职前几天的工时）。
    离职生效周之前的周（如重生旧报告）不受影响。

    offboard_date 语义 = 离职生效日（含），与 onboard_date（首个在职日，含）对称。
    """
    config = get_employees_config()

    # name_cn -> offboard_date（仅取配置了该字段的员工）
    offboard_map = {}
    for emp in config.get('employees', []):
        raw = emp.get('offboard_date')
        if not raw:
            continue
        try:
            offboard_map[emp.get('name_cn', '')] = (
                datetime.strptime(str(raw), '%Y-%m-%d').date()
            )
        except (ValueError, TypeError):
            continue  # 日期格式无效则忽略，不影响其他成员

    if not offboard_map:
        return df

    # 报告周的周日（ISO 周一为首日）
    week_monday = reference_date - timedelta(days=reference_date.weekday())
    week_sunday = week_monday + timedelta(days=6)

    departed = [
        name for name, off_date in offboard_map.items()
        if off_date <= week_sunday
    ]
    if not departed:
        return df

    return df[~df['成员_中文'].isin(departed)].copy()


def _week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _parse_date(raw) -> Optional[date]:
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw), '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return None


def resolve_standard_hours(emp: Dict, row_date: date) -> Optional[float]:
    """按 row_date 所属 ISO 周取员工的标准工时。

    standard_hours_history 每条 {before, hours}：row_date 所在周的周一早于
    before 所在周的周一时用该条 hours（多条取第一条命中的，按 before 从早到晚写）；
    都不命中则用当前 standard_hours。用于标准工时调整后，往期周仍按旧口径计算。
    """
    row_monday = _week_monday(row_date)
    for item in emp.get('standard_hours_history') or []:
        before = _parse_date(item.get('before'))
        if before and row_monday < _week_monday(before):
            return item.get('hours')
    return emp.get('standard_hours')


def get_rd_split_config() -> Dict:
    """研发项目剥离规则：{project_name, keywords}，未配置时 keywords 为空。"""
    cfg = get_employees_config().get('rd_split') or {}
    return {
        'project_name': cfg.get('project_name', '研发项目'),
        'keywords': [k for k in (cfg.get('keywords') or []) if k],
    }


def _split_rd_rows(df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """把研发项目工时从部门数据中剥离。

    仅对配置了 rd_split_from 的成员生效：行日期所在 ISO 周 >= rd_split_from 所在周，
    且项目名包含 rd_split.keywords 任一关键词 → 移入 rd_df。其他成员在同一项目上的
    工时仍留在部门数据中（算部门战略项目）。

    Returns
    -------
    (dept_df, rd_df)：rd_df 列结构与 df 相同，可能为空。
    """
    empty = df.iloc[0:0].copy()
    keywords = get_rd_split_config()['keywords']
    if not keywords or len(df) == 0:
        return df, empty

    # name_cn -> 生效周周一
    split_from = {}
    for emp in get_employees_config().get('employees', []):
        d = _parse_date(emp.get('rd_split_from'))
        if d:
            split_from[emp.get('name_cn', '')] = _week_monday(d)
    if not split_from:
        return df, empty

    def is_rd(row) -> bool:
        start = split_from.get(row['成员_中文'])
        if start is None or _week_monday(row['日期_date']) < start:
            return False
        name = str(row['项目名称_清理'])
        return any(kw in name for kw in keywords)

    mask = df.apply(is_rd, axis=1).astype(bool)
    if not mask.any():
        return df, empty

    rd_df = df[mask].copy()
    print(f"🧪 研发项目剥离：{len(rd_df)} 条 / {rd_df['工时 h'].sum():g}h 移出部门统计"
          f"（{'、'.join(sorted(rd_df['成员_中文'].unique()))}）")
    return df[~mask].copy(), rd_df


def summarize_rd_split(rd_df: Optional[pd.DataFrame], period: str = "本周") -> Optional[Dict]:
    """汇总某周期被剥离的研发项目工时。

    Returns
    -------
    {project_name, total_hours, members: [{name, hours}]}（按工时降序）；无数据时 None
    """
    if rd_df is None or len(rd_df) == 0 or '周期类型' not in rd_df.columns:
        return None
    sub = rd_df[rd_df['周期类型'] == period]
    if len(sub) == 0:
        return None
    by_member = sub.groupby('成员_中文')['工时 h'].sum().sort_values(ascending=False)
    return {
        'project_name': get_rd_split_config()['project_name'],
        'total_hours': round(float(sub['工时 h'].sum()), 1),
        'members': [
            {'name': name, 'hours': round(float(h), 1)} for name, h in by_member.items()
        ],
    }


def _add_employee_info(df: pd.DataFrame) -> pd.DataFrame:
    """添加员工配置信息"""
    config = get_employees_config()
    defaults = config.get('defaults', {})
    
    # 创建员工信息映射
    emp_info = {}
    emp_raw = {}
    for emp in config.get('employees', []):
        name_cn = emp.get('name_cn', '')
        emp_raw[name_cn] = emp
        emp_info[name_cn] = {
            'type': emp.get('type', '按需'),
            'standard_hours': emp.get('standard_hours'),
            'department': emp.get('department', ''),
            'leaves': emp.get('leaves', []),
            'onboard_date': emp.get('onboard_date')
        }
    
    def get_emp_type(name: str) -> str:
        return emp_info.get(name, {}).get('type', '按需')
    
    def get_standard_hours(row) -> Optional[float]:
        # 按行所在 ISO 周取值（standard_hours_history），同一周内一致
        emp = emp_raw.get(row['成员_中文'])
        return resolve_standard_hours(emp, row['日期_date']) if emp else None
    
    def get_department(name: str) -> str:
        return emp_info.get(name, {}).get('department', '')

    def get_onboard_date(name: str) -> Optional[str]:
        return emp_info.get(name, {}).get('onboard_date')

    df['员工类型'] = df['成员_中文'].apply(get_emp_type)
    df['标准工时'] = (
        df.apply(get_standard_hours, axis=1) if len(df) else pd.Series(dtype=float)
    )
    df['部门'] = df['成员_中文'].apply(get_department)
    df['入职日期'] = df['成员_中文'].apply(get_onboard_date)

    return df


def filter_by_period(df: pd.DataFrame, period: str) -> pd.DataFrame:
    """按周期过滤数据"""
    return df[df['周期类型'] == period].copy()


def get_employee_leaves(
    employee_name: str,
    start_date: date,
    end_date: date
) -> List[Dict]:
    """
    获取员工在指定期间的请假记录
    
    Returns
    -------
    List[Dict]
        请假记录列表，每条包含 start, end, type, days
    """
    config = get_employees_config()
    
    for emp in config.get('employees', []):
        if emp.get('name_cn') == employee_name:
            leaves = emp.get('leaves', [])
            filtered = []
            
            for leave in leaves:
                leave_start = datetime.strptime(leave['start'], '%Y-%m-%d').date()
                leave_end = datetime.strptime(leave['end'], '%Y-%m-%d').date()
                
                # 检查是否与查询期间重叠
                if leave_start <= end_date and leave_end >= start_date:
                    # 计算在查询期间内的请假天数（只计工作日，跨周末/法定假日不多扣）
                    actual_start = max(leave_start, start_date)
                    actual_end = min(leave_end, end_date)
                    days = get_holiday_helper().count_workdays(actual_start, actual_end)
                    
                    filtered.append({
                        'start': actual_start,
                        'end': actual_end,
                        'type': leave.get('type', '请假'),
                        'days': days
                    })
            
            return filtered
    
    return []
