"""Offline b5q unified APFS geometry and reversible GPT metadata preparation.

No device I/O or deployment interface. Actual APFS migration, authenticated
boot and recovery must be validated before this metadata can be deployed.
"""
import hashlib
import json
import struct
import uuid
import zlib

SECTOR = 4096
TAIL_RESERVE_BYTES = 10*2**30
TAIL_RESERVE_BLOCKS = TAIL_RESERVE_BYTES//SECTOR
APFS_TYPE = uuid.UUID('7c3457ef-0000-11aa-aa11-00306543ecac').bytes_le
# These are the OLD source/capture bounds, never the proposed merged bounds.
EXPECTED = {
    'userdata': (36, 3406336, 47595510),
    'macosroot': (37, 49692663, 62275574),
    'esp': (29, 3162880, 3367679),
    'boot': (21, 152448, 177023),
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def layout(source):
    if source.get('lba_bytes') != SECTOR:
        raise ValueError('Only the evidenced b5q 4Kn geometry is supported')
    parts = source['partitions']
    by = {p['name']: p for p in parts}
    if len(by) != len(parts) or len({p['number'] for p in parts}) != len(parts):
        raise ValueError('Duplicate GPT label or entry number')
    for name, expected in EXPECTED.items():
        p = by.get(name)
        if p is None or (p['number'], p['first_lba'], p['last_lba']) != expected:
            raise ValueError('Source geometry differs: ' + name)
    previous = 1
    for p in sorted(parts, key=lambda row: row['first_lba']):
        first, last = p['first_lba'], p['last_lba']
        if not isinstance(p['number'], int) or p['number'] < 1 or first <= previous or last < first:
            raise ValueError('GPT entry bounds or overlap')
        if p['size_bytes'] != (last-first+1)*SECTOR or p['byte_offset'] != first*SECTOR:
            raise ValueError('GPT listing byte geometry mismatch')
        previous = last
    data, root = by['userdata'], by['macosroot']
    first, merged_last = data['first_lba'], root['last_lba']
    for p in parts:
        if p['name'] not in ('userdata', 'macosroot') and p['first_lba'] <= merged_last and first <= p['last_lba']:
            raise ValueError('Another partition occupies the proposed merged extent')
    gap = (root['first_lba']-data['last_lba']-1)*SECTOR
    last = merged_last-TAIL_RESERVE_BLOCKS
    total = (last-first+1)*SECTOR
    return {
        'schema_version': 1,
        'status': 'OFFLINE_LAYOUT_VERIFIED_MIGRATION_NOT_IMPLEMENTED',
        'deployable': False,
        'sector_bytes': SECTOR,
        'source': {'kind': source.get('source', 'unknown'), 'live_device_verified': False,
                   'disk_lun': 'unknown until actual device and GPT metadata are verified'},
        'old': {'userdata_bytes': data['size_bytes'], 'macosroot_bytes': root['size_bytes'],
                'intervening_unallocated_bytes': gap, 'Data_APFS_offset_from_partition': 1048576},
        'merged_extent': {'first_lba': first, 'last_lba': merged_last,
                          'blocks': merged_last-first+1, 'bytes': (merged_last-first+1)*SECTOR},
        'reserved_tail': {
            'first_lba': last+1, 'last_lba': merged_last, 'blocks': TAIL_RESERVE_BLOCKS,
            'bytes': TAIL_RESERVE_BYTES, 'GB_decimal': TAIL_RESERVE_BYTES/10**9, 'GiB_binary': 10,
            'state': 'unallocated', 'GPT_entry': None, 'formatted': False, 'in_use': False,
            'inside_APFS_physical_store': False,
            'policy': 'Owner requested exactly 10GiB at the end of the old merged extent, unused for now; create no partition or filesystem here.',
        },
        'target': {
            'GPT_entry': 36, 'GPT_label': 'userdata',
            'GPT_type_uuid': str(uuid.UUID(bytes_le=APFS_TYPE)),
            'first_lba': first, 'last_lba': last, 'blocks': last-first+1,
            'bytes': total, 'GB_decimal': total/10**9, 'GiB_binary': total/2**30,
            'deleted_GPT_entry': 37, 'deleted_GPT_label': 'macosroot',
            'APFS_physical_store_first_lba': first,
            'APFS_physical_store_last_lba': last,
            'APFS_physical_store_blocks': last-first+1,
            'APFS_physical_store_bytes': total,
            'APFS_at_partition_start': True,
            'installation_mode': 'fresh-install; owner authorized clearing current macOS Data on 2026-11-29',
            'legacy_1MiB_B5QDATA1_envelope_retained': False,
            'space_policy': 'One physical store; native APFS volumes share container free space. Reserve exactly 10GiB outside APFS at the old merged extent tail, unallocated and unused. No fixed 48GiB System partition.',
            'volumes': [
                {'name': 'Macintosh HD', 'role': 'System', 'mount': '/',
                 'group': 'same-as-Data', 'readonly': True,
                 'sealed_boot_snapshot': 'required; preservation and boot authentication not yet implemented'},
                {'name': 'Macintosh HD - Data', 'role': 'Data',
                 'mount': '/System/Volumes/Data', 'group': 'same-as-System', 'readonly': False},
                {'name': 'Preboot', 'role': 'Preboot', 'mount': '/System/Volumes/Preboot'},
                {'name': 'Recovery', 'role': 'Recovery', 'mount': 'on demand'},
                {'name': 'VM', 'role': 'VM', 'mount': '/System/Volumes/VM'},
                {'name': 'Update', 'role': 'Update', 'mount': '/System/Volumes/Update'},
            ],
        },
        'preserved_GPT_entries': [p['number'] for p in parts if p['name'] not in ('userdata', 'macosroot')],
        'migration_order': [
            'Qualify a rollback boot image/kernel and archive both original GPT copies plus the authenticated original root input. Owner authorized clearing old macOS Data; user-data migration is not required.',
            'Use native macOS APFS tools on independent sparse images to create Data then its System sibling with -groupWith; preserve real System/Data role and group UUIDs.',
            'Create clean Data from the qualified initial account/policy seed and construct the authenticated System boot snapshot plus Preboot/Cryptex/Recovery content without modifying sealed source volumes. Old applications, files and pairing records may be discarded.',
            'Validate boot UUID selection, root authentication, native firmlinks, PackageKit complete target acceptance and rollback in the new storage path.',
            'Only after compatible boot inputs and recovery are verified, reinitialize the APFS target and both GPT copies; leave the reserved 10GiB tail unallocated, unformatted and unused, retaining the original GPT usable bounds and metadata locations. No in-place growth over still-required macosroot.',
            'Read back both GPT CRCs, container/volume UUIDs, System readonly state and actual Data/account contents before booting the matching image.',
        ],
        'blockers': [
            'Current B5qRootFormat/B5qDataFormat/B5qLogVolume reject the merged geometry or require the removed macosroot entry; matching root/Data/log discovery must be implemented and compiled.',
            'Moving the APFS physical store from userdata+1MiB to the partition start requires real filesystem migration or a verified relocation; changing GPT alone is insufficient.',
            'Native APFS group fixture success is not complete System boot, Installer acceptance, sealing or root authentication.',
            'Actual GPT identities must be supplied by the captured-metadata verifier; authenticated merged System and tested recovery image remain pending. This pure plan generator never accesses the phone.',
        ],
        'phone_accessed': False, 'GPT_written': False,
    }


def _header(blob, current, alternate, capacity):
    if len(blob) != SECTOR or blob[:8] != b'EFI PART':
        raise ValueError('Invalid 4Kn GPT header')
    revision, length, crc, reserved = struct.unpack_from('<4I', blob, 8)
    if revision != 0x10000 or not 92 <= length <= SECTOR or reserved:
        raise ValueError('GPT header shape')
    check = bytearray(blob[:length]);check[16:20] = bytes(4)
    if zlib.crc32(check) != crc:
        raise ValueError('GPT header CRC')
    here, other, first, last = struct.unpack_from('<4Q', blob, 24)
    entries, count, stride, table_crc = struct.unpack_from('<QIII', blob, 72)
    if (here, other) != (current, alternate) or not 1 < first <= last < capacity-1:
        raise ValueError('GPT header disk geometry')
    if not any(blob[56:72]) or not 37 <= count <= 8192 or not 128 <= stride <= 1024 or stride % 8:
        raise ValueError('GPT disk identity or entry geometry')
    table_bytes = count*stride
    blocks = (table_bytes+SECTOR-1)//SECTOR
    if table_bytes > 1048576 or not 1 < entries < capacity or entries+blocks > capacity-1:
        raise ValueError('GPT table geometry')
    if not (entries+blocks <= first or last < entries):
        raise ValueError('GPT metadata overlaps usable storage')
    if entries <= current < entries+blocks or entries <= alternate < entries+blocks:
        raise ValueError('GPT table overlaps header')
    return dict(length=length, first=first, last=last, entries=entries,
                count=count, stride=stride, table_crc=table_crc, blocks=blocks)


def metadata_delta(source, primary_header, primary_table, backup_header, backup_table, capacity):
    """Return before/after metadata ONLY from matching CRC-valid captured copies.

    Includes disk identities only as fingerprints. No API writes disks; generated
    records remain explicitly non-deployable until storage migration is complete.
    """
    plan = layout(source)
    # The capture still contains the old macosroot, including the future reserve.
    if not isinstance(capacity, int) or capacity <= plan['merged_extent']['last_lba']+2:
        raise ValueError('Disk capacity is insufficient')
    p = _header(primary_header, 1, capacity-1, capacity)
    b = _header(backup_header, capacity-1, 1, capacity)
    if p['entries'] != 2 or not b['last'] < b['entries'] <= capacity-1-b['blocks']:
        raise ValueError('Unexpected primary/backup GPT table location')
    if primary_header[40:72] != backup_header[40:72] or primary_header[80:92] != backup_header[80:92]:
        raise ValueError('Primary/backup GPT identity or table mismatch')
    if p['entries']+p['blocks'] > b['entries']:
        raise ValueError('GPT metadata copies overlap')
    size = p['count']*p['stride'];padded = p['blocks']*SECTOR
    if len(primary_table) != padded or len(backup_table) != padded:
        raise ValueError('GPT capture must contain complete table sectors')
    if primary_table[:size] != backup_table[:size] or zlib.crc32(primary_table[:size]) != p['table_crc']:
        raise ValueError('GPT table CRC or redundant-copy mismatch')
    listing = {row['number']: row for row in source['partitions']}
    active = {};ids = {};bounds = []
    for i in range(p['count']):
        entry = primary_table[i*p['stride']:(i+1)*p['stride']]
        if not any(entry[:16]):
            continue
        if not any(entry[16:32]):
            raise ValueError('Missing partition GUID')
        ids.setdefault(entry[16:32],[]).append(i+1)
        first, last = struct.unpack_from('<QQ', entry, 32)
        if not p['first'] <= first <= last <= p['last']:
            raise ValueError('Captured partition bounds outside usable range')
        try:name = entry[56:128].decode('utf-16le').split('\0', 1)[0]
        except UnicodeError:raise ValueError('Invalid GPT label encoding') from None
        row = listing.get(i+1)
        if row is None or (name, first, last) != (row['name'], row['first_lba'], row['last_lba']):
            raise ValueError('Captured GPT differs from the qualified listing')
        active[i+1] = entry;bounds.append((first,last))
    if set(active) != set(listing):
        raise ValueError('Captured GPT is missing listed entries')
    # Samsung's actual table repeats some unrelated vendor partition GUIDs.
    # Preserve those entries byte-for-byte; require both authorized targets
    # to remain unambiguous instead of "repairing" protected partition IDs.
    for number in (36,37):
        if len(ids[active[number][16:32]])!=1:
            raise ValueError('Authorized merge target GUID is aliased')
    bounds.sort()
    if any(a[1] >= c[0] for a,c in zip(bounds,bounds[1:])):
        raise ValueError('Captured GPT partitions overlap')
    table = bytearray(primary_table[:size])
    keep = (EXPECTED['userdata'][0]-1)*p['stride']
    remove = (EXPECTED['macosroot'][0]-1)*p['stride']
    table[keep:keep+16] = APFS_TYPE
    struct.pack_into('<Q',table,keep+40,plan['target']['last_lba'])
    table[remove:remove+p['stride']] = bytes(p['stride'])
    for number, entry in active.items():
        if number not in (36,37) and table[(number-1)*p['stride']:number*p['stride']] != entry:
            raise AssertionError('Unexpected GPT entry change')
    new_crc = zlib.crc32(table)
    def new_header(old, meta):
        value = bytearray(old)
        struct.pack_into('<I', value, 88, new_crc)
        value[16:20] = bytes(4)
        struct.pack_into('<I',value,16,zlib.crc32(value[:meta['length']]))
        return bytes(value)
    regions = []
    def add(lba, old, new):
        if len(old) != len(new) or len(old)%SECTOR:
            raise ValueError('Unaligned metadata record')
        regions.append(dict(first_lba=lba,blocks=len(old)//SECTOR,
                            before_sha256=sha(old),after_sha256=sha(new),
                            before_hex=old.hex(),after_hex=new.hex()))
    # Separate copy padding remains byte-identical even if captures differ there.
    add(p['entries'],primary_table,bytes(table)+primary_table[size:])
    add(1,primary_header,new_header(primary_header,p))
    add(b['entries'],backup_table,bytes(table)+backup_table[size:])
    add(capacity-1,backup_header,new_header(backup_header,b))
    return dict(schema_version=1,status='OFFLINE_METADATA_ONLY_DO_NOT_DEPLOY',deployable=False,
                live_device_verified=False,disk_capacity_blocks=capacity,
                source_listing_sha256=sha(json.dumps(source,sort_keys=True).encode()),
                disk_GUID_sha256=sha(primary_header[56:72]),
                changed_entries=[36,37],other_entries_byte_identical=True,
                disk_geometry=dict(first_usable_lba=p['first'],last_usable_lba=p['last'],
                                   primary_table_first_lba=p['entries'],backup_table_first_lba=b['entries'],
                                   backup_header_lba=capacity-1,usable_range_unchanged=True,
                                   metadata_locations_unchanged=True),
                preserved_unrelated_duplicate_GUID_entry_numbers=[v for v in ids.values()if len(v)>1],
                PMBR_changed=False,partition_content_changed=False,
                layout=plan,regions=regions,
                rollback='Exact original metadata included. Restoring GPT alone cannot undo overwritten root or migrated APFS content.')
