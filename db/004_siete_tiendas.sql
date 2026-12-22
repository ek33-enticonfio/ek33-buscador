-- EK33 Buscador - migracion 004 (21-dic-2026)
-- Las 7 tiendas que el sondeo del 21-dic mostro que dejan leer su catalogo
-- (precio + UPC) sin cuenta ni aprobacion. Valley Vet bloquea; Zoro espera CJ.

alter table tiendas add column if not exists sitemap text;
alter table tiendas add column if not exists marca_propia text;      -- se salta (la marca gana su Buy Box)
alter table productos_tienda add column if not exists buscado_amazon timestamptz;  -- null = falta buscar por UPC

insert into tiendas (nombre, nicho, fuente, url, excluir_comida_medicina, marca_propia, paginas_por_noche, notas) values
  ('Acme Tools',        'Herramientas', 'sitemap', 'https://www.acmetools.com',      false, null,      2500, 'Sondeo 21-dic: precio + UPC'),
  ('Ohio Power Tool',   'Herramientas', 'sitemap', 'https://www.ohiopowertool.com',  false, null,      2500, 'Sondeo 21-dic: precio + UPC'),
  ('Jeffers',           'Mascotas',     'sitemap', 'https://www.jefferspet.com',     true,  'Jeffers', 2500, 'Sondeo 21-dic: precio + UPC. Saltar medicinas y comida'),
  ('Printed Solid',     'Impresion 3D', 'sitemap', 'https://www.printedsolid.com',   false, null,      2500, 'Sondeo 21-dic: precio + UPC'),
  ('Vitacost',          'Suplementos',  'sitemap', 'https://www.vitacost.com',       false, 'Vitacost',2500, 'Sondeo 21-dic: precio + UPC. Revisar vencimiento'),
  ('Swanson',           'Suplementos',  'sitemap', 'https://www.swansonvitamins.com',false, 'Swanson', 2500, 'Sondeo 21-dic: precio + UPC. Saltar marca propia'),
  ('Bodybuilding.com',  'Suplementos',  'sitemap', 'https://www.bodybuilding.com',   false, 'Signature',2500, 'Sondeo 21-dic: precio + UPC. Saltar marca propia')
on conflict (nombre) do update set
  nicho = excluded.nicho, fuente = excluded.fuente, url = excluded.url,
  excluir_comida_medicina = excluded.excluir_comida_medicina, marca_propia = excluded.marca_propia,
  paginas_por_noche = excluded.paginas_por_noche, notas = excluded.notas, activa = true;

update tiendas set activa = false, notas = 'Bloquea al robot (403 en el sitemap, 21-dic). No se evita el bloqueo.'
  where nombre = 'Valley Vet';
update tiendas set activa = false where nombre = 'Zoro';   -- hasta que CJ apruebe

create index if not exists productos_tienda_pend_amazon on productos_tienda (buscado_amazon nulls first)
  where upc is not null and excluido = false;
