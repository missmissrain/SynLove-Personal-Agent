"""功能：在执行前按领域或案例标识筛选惰性探针，隔离单案例异常。
实现：登记三元组（标识、领域、回调），只执行命中的回调；不访问服务或数据。
注册参数：cases 为案例列表；only 默认为空，表示全部。
"""

from verification.ProbeResult import ProbeResult


class ProbeRunner:
    """验证探针共用的执行与筛选层。"""

    @staticmethod
    def run(cases, only=""):
        """cases 为惰性案例三元组；only 匹配领域或标识，异常只记录类型以免泄露凭据。"""
        results = []
        for ident, category, callback in cases:
            if only and only not in ident and only not in category:
                continue
            try:
                result = callback()
                if not isinstance(result, ProbeResult) or result.case_id != ident:
                    raise ValueError("探针回执标识无效")
                results.append(result)
            except Exception as error:
                results.append(ProbeResult(ident, ident, False,
                                           "探测失败：" + type(error).__name__, category=category))
        return results
