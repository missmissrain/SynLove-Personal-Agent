"""功能：视频站点鉴权异常；无注册参数，仅提示提供服务器自身Cookie，不打开用户浏览器。"""


class LoginRequired(RuntimeError):
    """缺少站点登录凭据时使用的明确异常。"""
