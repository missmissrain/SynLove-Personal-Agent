/**
 * 任务失败信息：从真实终态提取错误码与原因，脱敏后用于持久化和结果通知。
 * 注册参数无；默认正文最多1000字符，未知错误使用TASK_RUNTIME_ERROR，不伪造HTTP状态码。
 */
export declare class TaskFailure {
    /** value为异常或内核错误对象，fallback为宿主错误码；返回可安全回传的错误信息。 */
    normalize_error(value: any, fallback?: string): any;
    /** reason为turn/end的真实原因；仅处理内核error终态，不把取消或成功误判为模型失败。 */
    from_reason(reason: any): any;
    /** failure为脱敏后的错误；形成可持久化的短字符串，空值返回null。 */
    describe_error(failure: any): string | null;
    /** text为润色后的通知，error为持久化错误；确保已知错误码不被自然语言润色省略。 */
    ensure_code(text: string, error: any): string;
}
