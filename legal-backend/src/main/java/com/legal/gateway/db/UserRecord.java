package com.legal.gateway.db;

/** 一条用户记录。passwordHash 只在服务端流转，publicView() 输出时剥掉。 */
public record UserRecord(
    String username,
    String passwordHash,
    String role,
    String displayName,
    boolean enabled,
    String createdAt,
    String updatedAt
) {
    public boolean isAdmin() {
        return "admin".equalsIgnoreCase(role);
    }

    public String label() {
        return displayName == null || displayName.isBlank() ? username : displayName;
    }

    /** 去掉密码哈希的公开视图。 */
    public java.util.Map<String, Object> publicView() {
        java.util.Map<String, Object> m = new java.util.LinkedHashMap<>();
        m.put("username", username);
        m.put("displayName", label());
        m.put("role", role);
        m.put("enabled", enabled);
        m.put("createdAt", createdAt);
        m.put("updatedAt", updatedAt);
        return m;
    }
}
