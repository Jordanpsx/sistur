from app import db
from datetime import datetime
import pytz

BRT = pytz.timezone("America/Sao_Paulo")


class BotEscalationLog(db.Model):
    __tablename__ = "sistur_bot_escalation_logs"

    id               = db.Column(db.Integer, primary_key=True)
    source_id        = db.Column(db.Integer, nullable=True, index=True)
    inbox_id         = db.Column(db.Integer, nullable=True, index=True)
    conversation_id  = db.Column(db.String(64), nullable=False, index=True)
    pergunta_cliente = db.Column(db.Text, nullable=True)
    descricao_bot    = db.Column(db.Text, nullable=True)
    # pending | resolved | added_to_catalog
    status           = db.Column(db.String(32), nullable=False, default="pending")
    created_at       = db.Column(db.DateTime, default=lambda: datetime.now(BRT))
    updated_at       = db.Column(db.DateTime, default=lambda: datetime.now(BRT),
                                 onupdate=lambda: datetime.now(BRT))

    def to_dict(self):
        return {
            "id":               self.id,
            "source_id":        self.source_id,
            "inbox_id":         self.inbox_id,
            "conversation_id":  self.conversation_id,
            "pergunta_cliente": self.pergunta_cliente,
            "descricao_bot":    self.descricao_bot,
            "status":           self.status,
            "created_at":       self.created_at.isoformat() if self.created_at else None,
            "updated_at":       self.updated_at.isoformat() if self.updated_at else None,
        }
