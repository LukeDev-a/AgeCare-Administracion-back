from uuid import uuid4

import pytest
from sqlalchemy import select

from app import database, models
from app.config import get_settings
from app.security import now_utc

BASE = '/api/v1/admin'
pytestmark = pytest.mark.asyncio


async def test_public_products_follow_console_state_and_keep_writes_private(client, admin_headers):
    marker = 'Vitrina ' + uuid4().hex
    created = await client.post(BASE + '/marketplace/products', headers=admin_headers, json={
        'name': marker, 'category': 'Movilidad', 'vendor': 'Proveedor de prueba',
        'price_clp': None, 'external_url': 'https://example.com/producto'})
    assert created.status_code == 201
    item = created.json()
    async def visible():
        response = await client.get(BASE + '/marketplace/products', params={'q': marker})
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        return response.json()
    assert (await visible())['total'] == 0
    assert (await client.get(BASE + '/marketplace/products', params={'status': 'draft'})).status_code == 403
    endpoint = BASE + '/marketplace/products/' + item['id']
    assert (await client.patch(endpoint, json={'status': 'published'})).status_code == 401
    assert (await client.patch(endpoint, headers=admin_headers, json={'status': 'published'})).status_code == 200
    public = await visible()
    assert public['total'] == 1 and public['items'][0]['price_clp'] is None
    assert public['items'][0]['id'] == item['id']
    assert (await client.patch(endpoint, headers=admin_headers, json={'status': 'archived'})).status_code == 200
    assert (await visible())['total'] == 0
    assert (await client.get(BASE + '/marketplace/products', headers=admin_headers,
        params={'q': marker, 'status': 'archived'})).json()['total'] == 1


async def test_public_feed_redacts_internal_fields_and_audio_follows_publication(client, admin_headers, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), 'content_audio_dir', str(tmp_path))
    (tmp_path / 'public.wav').write_bytes(b'RIFF-test-audio')
    async with database._session_factory() as db:
        rows = []
        for status, approved, deleted in [('draft', True, False), ('published', True, False),
                                          ('published', False, False), ('published', True, True)]:
            item = models.ContentItem(type='news', title='Publicación ' + uuid4().hex,
                body='Texto de prueba para el catálogo.', tags=[], status=status,
                approved_version=1 if approved else None, text_version=1, tts_ready=True,
                audio_version=1, audio_file='public.wav', audio_status='ready',
                audio_error='Diagnóstico interno no público', reviewed_by_name='Personal privado',
                published_at=now_utc(), deleted_at=now_utc() if deleted else None,
                provenance={'rights_verified': True, 'author': 'Autor del medio',
                    'source': 'Medio', 'url': 'https://example.com/noticia',
                    'license': 'CC BY-SA 4.0', 'license_url': 'https://creativecommons.org/licenses/by-sa/4.0/',
                    'changes': 'Adaptación para AgeCare', 'internal_note': 'No mostrar'})
            db.add(item); rows.append(item)
        await db.commit()
        ids = [str(row.id) for row in rows]
    response = await client.get(BASE + '/content/feed', params={'page_size': 100})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    public = {row['id']: row for row in response.json()['items']}
    assert ids[1] in public and not ({ids[0], ids[2], ids[3]} & public.keys())
    item = public[ids[1]]
    assert item['attribution'] == 'Autor del medio' and item['source_url'] == 'https://example.com/noticia'
    assert not {'provenance', 'audio_error', 'reviewed_by_name', 'created_by_name', 'schedule_audio_exception'} & item.keys()
    assert (await client.get(item['audio_url'])).content == b'RIFF-test-audio'
    for identifier in [ids[0], ids[2], ids[3]]:
        assert (await client.get(BASE + f'/content/items/{identifier}/audio')).status_code == 404
    assert (await client.get(BASE + f'/content/items/{ids[0]}/audio', headers=admin_headers)).status_code == 200
    async with database._session_factory() as db:
        stored = await db.scalar(select(models.ContentItem).where(models.ContentItem.id == rows[1].id))
        stored.status = 'draft'; await db.commit()
    assert (await client.get(item['audio_url'])).status_code == 404
    assert (await client.get(BASE + '/content/items')).status_code == 401


@pytest.mark.parametrize('path', ['/marketplace/caregivers', '/marketplace/products', '/content/feed', '/content/items/00000000-0000-0000-0000-000000000001/audio'])
async def test_catalog_invalid_credentials_do_not_fall_back_to_public(client, path):
    assert (await client.get(BASE + path, headers={'Authorization': 'Bearer invalid'})).status_code == 401


@pytest.mark.parametrize('path', ['/marketplace/caregivers', '/marketplace/products', '/content/feed'])
async def test_catalog_keeps_staff_role_checks(client, analyst_headers, path):
    assert (await client.get(BASE + path, headers=analyst_headers)).status_code == 403


async def test_public_caregivers_follow_approval_and_hide_internal_data(client, admin_headers):
    marker = 'Perfil ' + uuid4().hex
    async with database.get_session_factory()() as db:
        row = models.CaregiverProfile(name=marker,email=uuid4().hex+'@example.test',zone='Zona pública',
            specialties=['Movilidad'],languages=['es'],certifications_count=2,certifications_verified=True,
            rating_avg=None,reviews_count=0,status='pending',internal_note='NOTA PRIVADA',
            reviewed_by_name='PERSONAL INTERNO',status_reason='MOTIVO INTERNO')
        db.add(row); await db.commit(); item_id = str(row.id); email = row.email
    path = BASE + '/marketplace/caregivers'
    async def get():
        return await client.get(path,params={'caregiver_id':item_id})
    assert (await get()).json()['total'] == 0
    assert (await client.get(path,params={'status':'pending'})).status_code == 403
    endpoint = path + '/' + item_id
    assert (await client.patch(endpoint,json={'status':'approved'})).status_code == 401
    assert (await client.patch(endpoint,headers=admin_headers,json={'status':'approved'})).status_code == 200
    response = await get()
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    public = response.json()['items'][0]
    assert set(public) == {'profession','accepts_requests','caregiver_id','name','zone','specialties','languages','certifications_count',
                           'certifications_verified','rating_avg','reviews_count'}
    assert public['name'] == marker and public['rating_avg'] is None
    assert 'PRIVADA' not in response.text and 'INTERNO' not in response.text and email not in response.text
    assert (await client.get(path,params={'q':email})).json()['total'] == 0
    staff = (await client.get(path,headers=admin_headers,params={'caregiver_id':item_id})).json()['items'][0]
    assert staff['internal_note'] == 'NOTA PRIVADA'
    assert (await client.patch(endpoint,headers=admin_headers,json={'status':'suspended','reason':'Revisión administrativa pendiente'})).status_code == 200
    assert (await get()).json()['items'] == []


async def test_public_caregiver_specialty_filter_precedes_pagination(client):
    zone = uuid4().hex
    async with database.get_session_factory()() as db:
        for index, specialty in enumerate(['Otra','Movilidad','Otra','Movilidad']):
            db.add(models.CaregiverProfile(name=f'Perfil {index}',email=uuid4().hex+'@example.test',zone=zone,
                specialties=[specialty],languages=['es'],certifications_verified=True,status='approved'))
        await db.commit()
    pages = []
    for page in (1,2):
        result = await client.get(BASE+'/marketplace/caregivers',params={'zone':zone,'specialty':'movilidad','page_size':1,'page':page})
        assert result.status_code == 200 and result.json()['total'] == 2
        assert len(result.json()['items']) == 1
        pages.append(result.json()['items'][0]['caregiver_id'])
    assert len(set(pages)) == 2
