"""Workspace authentication dependency re-exporting verified Supabase Auth."""

from app.auth.supabase_auth import WorkspaceUser, get_current_user, reset_auth_caches

__all__ = ["WorkspaceUser", "get_current_user", "reset_auth_caches"]
