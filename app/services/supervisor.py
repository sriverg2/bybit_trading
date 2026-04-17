"""Supervisor runtime controls."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.constants import RUNTIME_CONTROL_KEY
from app.db.models.runtime import RuntimeControl


class SupervisorService:
    """Pause, resume, and emergency-stop decisioning."""

    def get_state(self, session: Session) -> RuntimeControl:
        """Fetch or initialize the singleton runtime control row."""

        state = session.query(RuntimeControl).filter(RuntimeControl.control_key == RUNTIME_CONTROL_KEY).one_or_none()
        if state is None:
            state = RuntimeControl(control_key=RUNTIME_CONTROL_KEY)
            session.add(state)
            session.commit()
            session.refresh(state)
        return state

    def pause(self, session: Session) -> RuntimeControl:
        """Pause decisioning."""

        state = self.get_state(session)
        state.decisioning_paused = True
        session.commit()
        session.refresh(state)
        return state

    def resume(self, session: Session) -> RuntimeControl:
        """Resume decisioning if no emergency stop is active."""

        state = self.get_state(session)
        if not state.emergency_stop:
            state.decisioning_paused = False
            session.commit()
            session.refresh(state)
        return state

    def emergency_stop(self, session: Session) -> RuntimeControl:
        """Reject future signals until manually cleared."""

        state = self.get_state(session)
        state.decisioning_paused = True
        state.emergency_stop = True
        session.commit()
        session.refresh(state)
        return state

    def can_accept_new_signals(self, session: Session) -> bool:
        """Return whether runtime state allows new trading decisions."""

        state = self.get_state(session)
        return not state.decisioning_paused and not state.emergency_stop

