"""Generate the first-party VHS cassette icon without external assets."""
from pathlib import Path
import struct
from functools import lru_cache


def _bitmap(size):
    rows=[]
    for y in range(size):
        row=[]
        for x in range(size):
            px,py=x*64/size,y*64/size
            color=(21,21,21,255)
            if 6<=px<=57 and 13<=py<=50:color=(215,185,133,255)
            if 9<=px<=54 and 16<=py<=47:color=(30,30,30,255)
            if 13<=px<=50 and 21<=py<=37:color=(215,185,133,255)
            if 15<=px<=48 and 23<=py<=35:color=(21,21,21,255)
            for center in (24,40):
                distance=(px-center)**2+(py-29)**2
                if 13<=distance<=24:color=(215,185,133,255)
            if 20<=px<=43 and 42<=py<=44:color=(215,185,133,255)
            r,g,b,a=color;row.append(bytes((b,g,r,a)))
        rows.append(b''.join(row))
    mask=bytes(((size+31)//32)*4*size)
    return struct.pack('<IIIHHIIIIII',40,size,size*2,1,32,0,size*size*4,0,0,0,0)+b''.join(reversed(rows))+mask


@lru_cache(maxsize=4)
def ico_bytes(sizes=(16,32,48,64)):
    images=[_bitmap(size) for size in sizes]
    offset=6+16*len(sizes);entries=[]
    for size,data in zip(sizes,images):
        entries.append(struct.pack('<BBBBHHII',size%256,size%256,0,0,1,32,len(data),offset));offset+=len(data)
    return struct.pack('<HHH',0,1,len(sizes))+b''.join(entries)+b''.join(images)


if __name__=='__main__':
    Path(__file__).with_name('app.ico').write_bytes(ico_bytes())
