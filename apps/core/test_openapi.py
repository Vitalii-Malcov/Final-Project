"""Tests der API-Dokumentation (OpenAPI-Schema, Swagger UI, ReDoc).

Geprüft wird: Schema ohne Fehler und Warnungen, alle echten Endpunkte sind dokumentiert,
Gruppierung nach Tags, JWT-Sicherheitsschema, Filterparameter, englische Texte, öffentliche
Erreichbarkeit der Seiten und dass die Beispiele in der Dokumentation wirklich funktionieren.
"""
import re

from django.conf import settings
from django.contrib.staticfiles import finders
from django.urls import URLPattern, URLResolver, get_resolver
from drf_spectacular.drainage import GENERATOR_STATS
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.validation import validate_schema
from rest_framework.test import APITestCase

from apps.bookings.serializers import BOOKING_STATES
from apps.bookings.choices.statuses import BookingStatus
from apps.core import openapi
from apps.core.tests import FAST_HASHER, BaseAPITestCase
from apps.listings.serializers import ListingFilterSerializer
from apps.listings.serializers.search_serializers import ORDERING_CHOICES

API = '/api/v1/'
HTTP_METHODS = ('get', 'post', 'put', 'patch', 'delete')
TAG_NAMES = [tag['name'] for tag in settings.SPECTACULAR_SETTINGS['TAGS']]


def build_schema():
    """Erzeugt das Schema und gibt es zusammen mit den gesammelten Warnungen und Fehlern zurück."""
    GENERATOR_STATS.reset()
    schema = SchemaGenerator().get_schema(request=None, public=True)
    return schema, list(GENERATOR_STATS._warn_cache), list(GENERATOR_STATS._error_cache)


def operations(schema):
    """Liefert (Pfad, Methode, Operation) für jede dokumentierte Operation."""
    for path, item in schema['paths'].items():
        for method, operation in item.items():
            if method in HTTP_METHODS:
                yield path, method, operation


def normalize(path):
    """Vereinheitlicht Platzhalter: /listings/{id}/ und /listings/<uuid:pk>/ -> /listings/{}/."""
    return re.sub(r'\{[^}]+\}|<[^>]+>', '{}', path)


def real_api_routes():
    """Alle echten Routen unter /api/v1/ aus dem Django-URL-Resolver: Pfad -> Menge der Methoden."""
    routes = {}

    def walk(patterns, prefix):
        for pattern in patterns:
            route = prefix + str(pattern.pattern)
            if isinstance(pattern, URLResolver):
                walk(pattern.url_patterns, route)
            elif isinstance(pattern, URLPattern) and route.startswith('api/v1/'):
                view_class = pattern.callback.view_class
                methods = {m for m in HTTP_METHODS if hasattr(view_class, m)}
                routes[normalize('/' + route)] = methods

    walk(get_resolver().url_patterns, '')
    return routes


class SchemaQualityTests(BaseAPITestCase):
    """Das Schema selbst: Gültigkeit, Vollständigkeit, Qualität der Beschreibungen."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.schema, cls.warnings, cls.errors = build_schema()

    def test_schema_generation_has_no_warnings_or_errors(self):
        self.assertEqual(self.errors, [], f'Schema errors: {self.errors}')
        self.assertEqual(self.warnings, [], f'Schema warnings: {self.warnings}')

    def test_schema_is_valid_openapi_3(self):
        validate_schema(self.schema)  # wirft eine Exception bei Verstößen gegen die OpenAPI-Spezifikation
        self.assertTrue(self.schema['openapi'].startswith('3.'))
        self.assertEqual(self.schema['info']['title'], 'Rental Housing API')
        self.assertTrue(self.schema['info']['description'])

    def test_every_real_endpoint_and_method_is_documented(self):
        documented = {}
        for path, method, _ in operations(self.schema):
            documented.setdefault(normalize(path), set()).add(method)
        self.assertEqual(documented, real_api_routes())

    def test_tag_definitions_match_settings(self):
        self.assertEqual([tag['name'] for tag in self.schema['tags']], TAG_NAMES)
        self.assertEqual(
            TAG_NAMES,
            [openapi.TAG_AUTH, openapi.TAG_USERS, openapi.TAG_LISTINGS, openapi.TAG_SEARCH,
             openapi.TAG_BOOKINGS, openapi.TAG_REVIEWS],
        )
        for tag in self.schema['tags']:
            self.assertTrue(tag['description'], tag['name'])

    def test_endpoints_are_grouped_into_the_right_tags(self):
        def expected_tag(path):
            relative = path[len(API):]
            if relative.startswith('auth/me'):
                return openapi.TAG_USERS
            if relative.startswith('auth/'):
                return openapi.TAG_AUTH
            if relative.startswith('bookings/'):
                return openapi.TAG_BOOKINGS
            if relative.endswith('/reviews/'):
                return openapi.TAG_REVIEWS
            if relative.startswith('listings/searches/'):
                return openapi.TAG_SEARCH
            return openapi.TAG_LISTINGS

        for path, method, operation in operations(self.schema):
            self.assertEqual(operation['tags'], [expected_tag(path)], f'{method.upper()} {path}')

    def test_every_operation_is_described(self):
        operation_ids = []
        for path, method, operation in operations(self.schema):
            label = f'{method.upper()} {path}'
            self.assertTrue(operation.get('summary'), f'{label}: summary missing')
            self.assertGreater(len(operation.get('description', '')), 30, f'{label}: description too short')
            self.assertTrue(any(code.startswith('2') for code in operation['responses']), label)
            operation_ids.append(operation['operationId'])
        self.assertEqual(len(operation_ids), len(set(operation_ids)), 'operationId must be unique')

    def test_documentation_is_english_only(self):
        text = str(self.schema)
        self.assertEqual(re.findall('[Ѐ-ӿ]+', text), [], 'Cyrillic text found in the OpenAPI schema')

    def test_jwt_bearer_security_scheme(self):
        scheme = self.schema['components']['securitySchemes']['jwtAuth']
        self.assertEqual((scheme['type'], scheme['scheme'], scheme['bearerFormat']), ('http', 'bearer', 'JWT'))
        self.assertIn('Authorize'.lower(), (self.schema['info']['description']).lower())

    def test_security_requirements_match_real_access_rules(self):
        paths = self.schema['paths']
        # Öffentlich ohne Token: kein "security"-Eintrag.
        for path, method in [
            (f'{API}auth/login/', 'post'), (f'{API}auth/register/', 'post'), (f'{API}auth/refresh/', 'post'),
            (f'{API}listings/popular/', 'get'), (f'{API}listings/searches/popular/', 'get'),
            (f'{API}listings/{{listing_id}}/reviews/', 'get'),
        ]:
            self.assertFalse(paths[path][method].get('security'), f'{method} {path} should be public')
        # Token optional bei öffentlichen Seiten, die mit Token mehr tun (Ansichten, Suchverlauf zählen).
        for path in (f'{API}listings/', f'{API}listings/{{id}}/'):
            self.assertEqual(paths[path]['get']['security'], [{}, {'jwtAuth': []}])
        # Alles Weitere verlangt ein Token und dokumentiert 401.
        for path, method, operation in operations(self.schema):
            if operation.get('security') == [{'jwtAuth': []}]:
                self.assertIn('401', operation['responses'], f'{method.upper()} {path} should document 401')

    def test_listing_filter_parameters_are_documented(self):
        expected = set(ListingFilterSerializer().fields) | {'page', 'page_size'}
        for path in (f'{API}listings/', f'{API}listings/my/'):
            parameters = {p['name']: p for p in self.schema['paths'][path]['get']['parameters']}
            self.assertEqual(set(parameters), expected, path)
            self.assertTrue(all(p['description'] for p in parameters.values()), path)
            self.assertEqual(sorted(parameters['ordering']['schema']['enum']), sorted(ORDERING_CHOICES))

    def test_booking_filter_parameters_are_documented(self):
        paths = self.schema['paths']
        state = {p['name']: p for p in paths[f'{API}bookings/']['get']['parameters']}['state']
        self.assertEqual(sorted(state['schema']['enum']), sorted(BOOKING_STATES))
        status = {p['name']: p for p in paths[f'{API}bookings/requests/']['get']['parameters']}['status']
        self.assertEqual(sorted(status['schema']['enum']), sorted(BookingStatus.values))
        limit = {p['name'] for p in paths[f'{API}listings/searches/popular/']['get']['parameters']}
        self.assertEqual(limit, {'limit'})

    def test_paginated_endpoints_use_the_pagination_envelope(self):
        paginated = {
            f'{API}listings/': 'PaginatedListingList',
            f'{API}listings/my/': 'PaginatedListingList',
            f'{API}listings/popular/': 'PaginatedListingList',
            f'{API}listings/{{listing_id}}/reviews/': 'PaginatedReviewList',
            f'{API}listings/searches/my/': 'PaginatedSearchQueryList',
            f'{API}bookings/': 'PaginatedBookingList',
            f'{API}bookings/requests/': 'PaginatedBookingList',
        }
        for path, component in paginated.items():
            schema = self.schema['paths'][path]['get']['responses']['200']['content']['application/json']['schema']
            self.assertEqual(schema, {'$ref': f'#/components/schemas/{component}'}, path)
            names = {p['name'] for p in self.schema['paths'][path]['get']['parameters']}
            self.assertLessEqual({'page', 'page_size'}, names, path)
            self.assertEqual(
                set(self.schema['components']['schemas'][component]['properties']),
                {'count', 'next', 'previous', 'results'},
            )

    def test_request_bodies_are_documented_for_write_endpoints(self):
        paths = self.schema['paths']
        for path, method in [
            (f'{API}auth/register/', 'post'), (f'{API}auth/login/', 'post'), (f'{API}auth/refresh/', 'post'),
            (f'{API}auth/logout/', 'post'), (f'{API}auth/me/roles/', 'post'),
            (f'{API}listings/', 'post'), (f'{API}listings/{{id}}/', 'put'), (f'{API}listings/{{id}}/', 'patch'),
            (f'{API}listings/{{id}}/toggle-status/', 'patch'),
            (f'{API}bookings/', 'post'), (f'{API}listings/{{listing_id}}/reviews/', 'post'),
        ]:
            self.assertIn('requestBody', paths[path][method], f'{method.upper()} {path}')
        # Aktionen ohne Body.
        for action in ('cancel', 'confirm', 'reject'):
            self.assertNotIn('requestBody', paths[f'{API}bookings/{{id}}/{action}/']['patch'])

    def test_secrets_are_not_part_of_response_schemas(self):
        schemas = self.schema['components']['schemas']
        for name in ('User', 'Register', 'Owner', 'Booking', 'Review', 'Listing'):
            for field, definition in schemas[name]['properties'].items():
                if field in ('password', 're_password'):
                    self.assertTrue(definition.get('writeOnly'), f'{name}.{field} must be write-only')
        self.assertNotIn('password', schemas['User']['properties'])
        for private in ('email', 'phone'):
            self.assertNotIn(private, schemas['Owner']['properties'])


class DocumentationPagesTests(BaseAPITestCase):
    """Die ausgelieferten Seiten: Schema, Swagger UI, ReDoc, Weiterleitung der Startseite."""

    def test_schema_endpoint_is_public_and_returns_openapi(self):
        response = self.client.get('/api/schema/', HTTP_ACCEPT='application/vnd.oai.openapi+json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['info']['title'], 'Rental Housing API')
        self.assertIn('/api/v1/listings/', response.json()['paths'])

    def test_schema_endpoint_supports_yaml_and_format_parameter(self):
        yaml_response = self.client.get('/api/schema/')
        self.assertEqual(yaml_response.status_code, 200)
        self.assertIn(b'openapi: 3.', yaml_response.content)
        self.assertEqual(self.client.get('/api/schema/?format=json').status_code, 200)

    def test_documentation_ignores_an_invalid_token(self):
        # Die Dokumentation muss immer erreichbar sein, auch mit abgelaufenem Token im Browser.
        self.client.credentials(HTTP_AUTHORIZATION='Bearer not-a-valid-token')
        for url in ('/api/schema/', '/api/docs/', '/api/redoc/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_swagger_ui_page_uses_local_static_files(self):
        response = self.client.get('/api/docs/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('/api/schema/', html)
        self.assertIn('/static/drf_spectacular_sidecar/swagger-ui-dist/swagger-ui-bundle.js', html)
        self.assertNotIn('cdn.jsdelivr', html)  # nichts von externen Servern laden
        # Sicherheit: kein JWT im localStorage des Browsers und keine Anfragen an validator.swagger.io.
        self.assertIn('"persistAuthorization": false', html)
        self.assertIn('"validatorUrl": null', html)
        self.assertNotIn('validator.swagger.io', html)

    def test_redoc_page_uses_local_static_files(self):
        response = self.client.get('/api/redoc/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('/api/schema/', html)
        self.assertIn('/static/drf_spectacular_sidecar/redoc/bundles/redoc.standalone.js', html)
        self.assertNotIn('cdn.jsdelivr', html)

    def test_documentation_static_files_exist(self):
        for name in ('swagger-ui-dist/swagger-ui-bundle.js', 'swagger-ui-dist/swagger-ui.css',
                     'swagger-ui-dist/swagger-ui-standalone-preset.js', 'redoc/bundles/redoc.standalone.js'):
            self.assertTrue(finders.find(f'drf_spectacular_sidecar/{name}'), name)

    def test_root_redirects_to_swagger_ui(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 302)  # nicht permanent: kein Browser-Cache des Ziels
        self.assertEqual(response['Location'], '/api/docs/')
        self.assertEqual(self.client.get('/', follow=True).status_code, 200)

    def test_documentation_does_not_open_the_api(self):
        # Die Dokumentation ist öffentlich, die geschützten Endpunkte bleiben es nicht.
        for url in (f'{API}auth/me/', f'{API}bookings/', f'{API}listings/my/'):
            self.assertEqual(self.client.get(url).status_code, 401, url)
        self.assertEqual(self.client.post(f'{API}listings/', {}).status_code, 401)


@FAST_HASHER
class DocumentedExamplesWorkTests(APITestCase):
    """Die Beispiele aus der Dokumentation müssen mit der echten API funktionieren."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.schema, _, _ = build_schema()

    def example(self, path, method, name):
        content = self.schema['paths'][path][method]['requestBody']['content']['application/json']
        # Spectacular macht aus dem Namen einen Schlüssel; der Originalname steht in "summary".
        matches = [e['value'] for e in content['examples'].values() if e.get('summary') == name]
        self.assertEqual(len(matches), 1, f'example "{name}" not found')
        return matches[0]

    def test_register_login_and_profile_examples(self):
        register = self.example(f'{API}auth/register/', 'post', 'Register a tenant and landlord')
        response = self.client.post(f'{API}auth/register/', register, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertNotIn('password', response.json())
        self.assertEqual(sorted(response.json()['roles']), ['landlord', 'tenant'])

        login = self.example(f'{API}auth/login/', 'post', 'Sign in')
        response = self.client.post(f'{API}auth/login/', login, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual({'access', 'refresh', 'user'}, set(response.json()))

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {response.json()["access"]}')
        self.assertEqual(self.client.get(f'{API}auth/me/').json()['email'], login['email'])

    def test_create_listing_example(self):
        register = self.example(f'{API}auth/register/', 'post', 'Register a tenant and landlord')
        self.client.post(f'{API}auth/register/', register, format='json')
        token = self.client.post(
            f'{API}auth/login/', self.example(f'{API}auth/login/', 'post', 'Sign in'), format='json',
        ).json()['access']
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

        listing = self.example(f'{API}listings/', 'post', 'New apartment')
        response = self.client.post(f'{API}listings/', listing, format='json')
        self.assertEqual(response.status_code, 201, response.content)

        # Die dokumentierten Filter-Beispiele liefern das neue Objekt.
        found = self.client.get(f'{API}listings/', {'search': 'flat balcony', 'city': 'berlin', 'housing_type': 'apartment,house',
                                                    'ordering': '-price'})
        self.assertEqual(found.status_code, 200, found.content)
        self.assertEqual(found.json()['count'], 1)

    def test_role_and_toggle_examples_are_accepted(self):
        register = self.example(f'{API}auth/register/', 'post', 'Register a tenant and landlord')
        self.client.post(f'{API}auth/register/', register, format='json')
        token = self.client.post(
            f'{API}auth/login/', self.example(f'{API}auth/login/', 'post', 'Sign in'), format='json',
        ).json()['access']
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

        role = self.example(f'{API}auth/me/roles/', 'post', 'Become a landlord')
        self.assertEqual(self.client.post(f'{API}auth/me/roles/', role, format='json').status_code, 200)

        listing = self.client.post(
            f'{API}listings/', self.example(f'{API}listings/', 'post', 'New apartment'), format='json',
        ).json()
        toggle = self.example(f'{API}listings/{{id}}/toggle-status/', 'patch', 'Hide explicitly')
        response = self.client.patch(f'{API}listings/{listing["id"]}/toggle-status/', toggle, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()['is_active'])
