"""Entrega puntual de una encuesta autorizada, sin activar los workers generales."""
import argparse
import asyncio
from sqlalchemy import select
from app import models
from app.database import get_session_factory
from app.ticket_surveys import deliver_pending


async def run(number, recipient, send):
    async with get_session_factory()() as db:
        ticket = await db.scalar(select(models.Ticket).where(models.Ticket.number == number))
        if ticket is None or ticket.requester_email.lower() != recipient.strip().lower():
            raise RuntimeError('El ticket no coincide con el destinatario autorizado.')
        survey = await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id == ticket.id))
        if survey is None:
            raise RuntimeError('Todavía no hay encuesta para ese ticket; resuélvelo desde la consola.')
        if survey.delivery_status != 'queued':
            print(f'Ticket #{number}: {survey.delivery_status}. No se envió otro correo.')
            return
        ticket_id = ticket.id
        print(f'Ticket #{number}: encuesta en cola para el destinatario indicado.')
    if not send:
        print('Comprobación sin envío. Usa --send solo para un destinatario autorizado.')
        return
    if not await deliver_pending(ticket_id=ticket_id, recipient=recipient.strip()):
        raise RuntimeError('No se entregó la encuesta; revisa su estado o el próximo intento.')
    async with get_session_factory()() as db:
        survey = await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id == ticket_id))
        print(f'Ticket #{number}: {survey.delivery_status}. No se procesaron otros correos.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ticket-number', type=int, required=True)
    parser.add_argument('--recipient', required=True)
    parser.add_argument('--send', action='store_true')
    args = parser.parse_args()
    asyncio.run(run(args.ticket_number, args.recipient, args.send))
