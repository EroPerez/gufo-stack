#!/usr/bin/env python3
"""Parchea la cabecera de un GGUF para quitar dimensiones 1 finales.

El conversor del modelo fable5-coder escribio todos los tensores con ndim=4
(dims..., 1, 1). El cargador de Gufo exige ndim<=3 (y ndim==2 para
token_embd), por lo que rechaza el archivo con "missing token_embd.weight".

Como funciona el formato (verificado en src/formats/gguf/src/header.rs del
repo gufo-org/gufo):
  - los "offset" de cada tensor son relativos al INICIO DE LA SECCION DE
    DATOS del archivo (en GGUF divididos, a la de cada parte);
  - data_start = fin de la seccion de info de tensores, alineado a
    general.alignment (32 por defecto);
  - la posicion fisica de un tensor = data_start + offset.

El parche reescribe la seccion de info de tensores con las dimensiones
finales recortadas (quitando unos finales). La seccion mas pequena hace que
data_start se recalcule mas cerca; para que la posicion fisica de los datos
NO cambie (no se copian 50 GB), se rellena con ceros hasta el data_start
original y se suman las bytes liberadas a cada offset. Los datos del modelo
quedan intactos; solo se reescribe la cabecera in-place.

Antes de escribir guarda la cabecera original en <archivo>.hdr.bak.
"""
import struct, sys, os

SIZES = {0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}
DEFAULT_ALIGNMENT = 32

def u32(b, o): return struct.unpack_from('<I', b, o)[0]
def u64(b, o): return struct.unpack_from('<Q', b, o)[0]

def align_up(x, a): return (x + a - 1) // a * a

def patch(path, apply=False, force=False):
    sz = os.path.getsize(path)
    HDR = 32 * 1024 * 1024  # la seccion de tensores cabe holgadamente
    with open(path, 'rb') as f:
        head = f.read(HDR)
    assert head[:4] == b'GGUF', 'no es GGUF'
    ver = u32(head, 4)
    n_tensors, n_kv = struct.unpack_from('<QQ', head, 8)
    assert ver in (2, 3), f'version {ver} no soportada'

    # --- recorre la seccion KV ---
    o = 24
    alignment = DEFAULT_ALIGNMENT
    def skip_val(o, t):
        nonlocal alignment
        if t in SIZES: return o + SIZES[t]
        if t == 8: return o + 8 + u64(head, o)
        if t == 9:
            et = u32(head, o); n = u64(head, o + 4)
            o += 12
            for _ in range(n):
                o = skip_val(o, et)
            return o
        raise ValueError(f'tipo {t} desconocido en offset {o}')
    for _ in range(n_kv):
        n = u64(head, o)
        key = head[o+8:o+8+n]
        o += 8 + n
        t = u32(head, o)
        if key == b'general.alignment' and t == 4:
            alignment = u32(head, o + 4)
        o = skip_val(o + 4, t)
    ti_start = o
    assert alignment > 0 and (alignment & (alignment - 1)) == 0

    # --- recorre la seccion de info de tensores ---
    entries = []  # (name_start, name_len, nd, dims_off, type_off, off_off)
    o = ti_start
    for _ in range(n_tensors):
        nlen = u64(head, o)
        name_start = o + 8
        nd_pos = name_start + nlen
        nd = u32(head, nd_pos)
        assert 1 <= nd <= 16
        dims_off = nd_pos + 4
        type_off = dims_off + 8 * nd
        off_off = type_off + 4
        entries.append((name_start, nlen, nd, dims_off, type_off, off_off))
        o = off_off + 8
    ti_end = o
    assert ti_end <= HDR, 'seccion de tensores no cabe en el buffer'

    data_start_old = align_up(ti_end, alignment)
    data_size_old = sz - data_start_old

    # --- construye la nueva seccion de tensores ---
    out = bytearray()
    trimmed = 0
    ndist = {}
    for (ns, nl, nd, doff, toff, ooff) in entries:
        name = bytes(head[ns:ns+nl])
        dims = list(struct.unpack_from(f'<{nd}Q', head, doff))
        ttype = u32(head, toff)
        off = u64(head, ooff)
        newdims = list(dims)
        while len(newdims) > 1 and newdims[-1] == 1:
            newdims.pop()
        if len(newdims) != nd:
            trimmed += 1
        ndist[len(newdims)] = ndist.get(len(newdims), 0) + 1
        out += struct.pack('<Q', nl) + name
        out += struct.pack('<I', len(newdims))
        out += struct.pack(f'<{len(newdims)}Q', *newdims)
        out += struct.pack('<I', ttype)
        out += struct.pack('<Q', off)  # se desplaza abajo
    new_ti = bytearray(out)
    ti_end_new = ti_start + len(new_ti)
    data_start_new = align_up(ti_end_new, alignment)
    shift = data_start_old - data_start_new
    assert shift >= 0

    # --- valida que los offsets siguen siendo coherentes ---
    # (en pruebas con cabeceras truncadas los offsets pasan del tamano del
    # buffer de prueba; eso solo es fatal al aplicar sobre el archivo real)
    out_of_range = 0
    o = ti_start
    for (ns, nl, nd, doff, toff, ooff) in entries:
        off = u64(head, ooff)
        assert off % alignment == 0, f'offset {off} no alineado'
        if off > data_size_old:
            out_of_range += 1

    # --- aplica el desplazamiento a los offsets nuevos ---
    p = 0
    for (ns, nl, nd, doff, toff, ooff) in entries:
        nlen_new = u64(new_ti, p)
        nd_new = u32(new_ti, p + 8 + nlen_new)
        off_pos = p + 8 + nlen_new + 4 + 8 * nd_new + 4
        old = struct.unpack_from('<Q', new_ti, off_pos)[0]
        struct.pack_into('<Q', new_ti, off_pos, old + shift)
        p = off_pos + 8
    assert p == len(new_ti)

    # --- nueva cabecera: KV + nueva seccion + ceros hasta data_start_old ---
    new_head = bytearray(head[:ti_start]) + new_ti
    new_head += b'\x00' * (data_start_old - len(new_head))
    assert len(new_head) == data_start_old

    # --- verificacion final: re-parsea y comprueba posiciones fisicas ---
    o = ti_start
    max_phys = 0
    for (ns, nl, nd, doff, toff, ooff) in entries:
        nlen = u64(new_head, o)
        ndn = u32(new_head, o + 8 + nlen)
        off_pos = o + 8 + nlen + 4 + 8 * ndn + 4
        off_new = u64(new_head, off_pos)
        off_old = u64(head, ooff)
        assert off_new - off_old == shift
        assert off_new % alignment == 0
        assert data_start_new + off_new == data_start_old + off_old
        max_phys = max(max_phys, off_new)
        o = off_pos + 8
    if out_of_range:
        if apply and not force:
            raise SystemExit(f'{out_of_range} offsets fuera de la seccion de datos; abortando')
        print(f'  AVISO: {out_of_range} offsets fuera del tamano del buffer '
              '(esperado si el archivo esta truncado)')

    print(f'{path}:')
    print(f'  tensores={n_tensors} kv={n_kv} recortados={trimmed}/{n_tensors}')
    print(f'  ndim nuevos: {ndist}')
    print(f'  alignment={alignment} data_start {data_start_old} -> recalculado {data_start_new}, shift=+{shift}')
    print(f'  cabecera a reescribir: {data_start_old} bytes (los datos no se tocan)')

    if apply:
        bak = path + '.hdr.bak'
        if not os.path.exists(bak):
            with open(bak, 'wb') as f:
                f.write(head[:data_start_old])
            print(f'  backup: {bak}')
        else:
            print(f'  AVISO: ya existe {bak}; no se sobrescribe')
        fd = os.open(path, os.O_RDWR)
        try:
            written = 0
            while written < len(new_head):
                written += os.pwrite(fd, new_head[written:], written)
            os.fsync(fd)
        finally:
            os.close(fd)
        print('  CABECERA PARCHEADA (datos intactos)')
    else:
        print('  (modo prueba: no se escribio nada; usa --apply)')

if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('-')]
    patch(args[0], apply='--apply' in sys.argv, force='--force' in sys.argv)
