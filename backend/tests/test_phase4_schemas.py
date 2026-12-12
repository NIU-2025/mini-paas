import unittest
from unittest.mock import patch
from pydantic import ValidationError
from app.schemas.instance import InstanceCreate
from app.schemas.image import ImageCreate


class Phase4SchemaTests(unittest.TestCase):
    def setUp(self):
        for name, value in [('instance_max_cpu_millicores', 1000), ('instance_max_memory_mib', 1024),
                            ('instance_max_storage_gib', 10)]:
            setting = patch(f'app.schemas.instance.settings.{name}', value)
            setting.start()
            self.addCleanup(setting.stop)

    def test_namespace_and_privileged_fields_are_rejected(self):
        values = dict(name='my-app', image_id=1, cpu_millicores=500, memory_mib=512, storage_gib=5)
        for field in ('namespace', 'namespace_name', 'owner_user_id', 'image_ref', 'command'):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                InstanceCreate(**values, **{field: 'other'})

    def test_instance_spec_and_name_rejected(self):
        for name, cpu in [('Bad', 500), ('app', 249)]:
            with self.subTest(name=name, cpu=cpu), self.assertRaises(ValidationError):
                InstanceCreate(name=name, image_id=1, cpu_millicores=cpu, memory_mib=512, storage_gib=5)

    def test_custom_values_within_limits_are_allowed(self):
        instance = InstanceCreate(name='app', image_id=1, cpu_millicores=750, memory_mib=768, storage_gib=3)
        self.assertEqual((instance.cpu_millicores, instance.memory_mib, instance.storage_gib), (750, 768, 3))

    def test_custom_values_up_to_new_configured_bounds(self):
        with patch('app.schemas.instance.settings.instance_max_cpu_millicores', 2000), \
             patch('app.schemas.instance.settings.instance_max_memory_mib', 2048), \
             patch('app.schemas.instance.settings.instance_max_storage_gib', 20):
            instance = InstanceCreate(name='app', image_id=1, cpu_millicores=700, memory_mib=1700, storage_gib=5)
            self.assertEqual((instance.cpu_millicores, instance.memory_mib, instance.storage_gib), (700, 1700, 5))
            self.assertEqual(InstanceCreate(name='app', image_id=1, cpu_millicores=2000, memory_mib=2048, storage_gib=20).storage_gib, 20)

    def test_spec_bounds_and_fractional_inputs_rejected(self):
        values = dict(name='app', image_id=1, cpu_millicores=500, memory_mib=512, storage_gib=5)
        for field, value in [('cpu_millicores', 249), ('memory_mib', 255), ('storage_gib', 0),
                             ('cpu_millicores', 1001), ('memory_mib', 1025), ('storage_gib', 11),
                             ('cpu_millicores', 500.5)]:
            with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                InstanceCreate(**{**values, field: value})

    def test_configured_maximum_changes_validation(self):
        with patch('app.schemas.instance.settings.instance_max_cpu_millicores', 750):
            with self.assertRaises(ValidationError):
                InstanceCreate(name='app', image_id=1, cpu_millicores=751, memory_mib=512, storage_gib=5)
            self.assertEqual(InstanceCreate(name='app', image_id=1, cpu_millicores=750, memory_mib=512, storage_gib=5).cpu_millicores, 750)

    def test_image_validation(self):
        with self.assertRaises(ValidationError):
            ImageCreate(display_name='bad', image_ref='nginx: latest')
        with self.assertRaises(ValidationError):
            ImageCreate(display_name='bad', image_ref='nginx:latest', image_pull_secrets=['x'])

    def test_ssh_opt_in_is_strict_boolean_and_defaults_false(self):
        values = dict(name='app', image_id=1, cpu_millicores=500, memory_mib=512, storage_gib=5)
        self.assertFalse(InstanceCreate(**values).ssh_enabled)
        with self.assertRaises(ValidationError):
            InstanceCreate(**values, ssh_enabled='true')
