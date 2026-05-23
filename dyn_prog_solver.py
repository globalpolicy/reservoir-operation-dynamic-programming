from __future__ import annotations

NUM_STAGES=4 # =number of days if daily operation
STORAGE_CAP=4 # max. storage capacity
STORAGE_MIN=0 # min. deadpool storage
STORAGE_GRANULARITY=1 # interval between valid consecutive storage values
PENSTOCK_CAP=9999 # same unit as storage per day
PENSTOCK_GRANULARITY=1 # interval between valid consecutive penstock release values

inflows=[2,3,1,2] # length must equal NUM_STAGES. units must be same as storage per day. first stage to last.
benefits={ # penstock release : benefit
    0:-100,
    1:250,
    2:320,
    3:480,
    4:520,
    5:520,
    6:410,
    7:120
}

def benefit_fn(penstock, storage):
    return benefits[penstock]

def new_storage_fn(storage, penstock, inflow):

    naive_new_storage = storage + inflow - penstock

    actual_new_storage = min(naive_new_storage, STORAGE_CAP)
    overflow = max(0, naive_new_storage - STORAGE_CAP)
    return actual_new_storage, overflow

class StageTable:
    import sqlite3 as db

    instance_count : int = 0 # "static" across all instances of the class

    _instance_id : int # unique for each instance of this class
    _prev_stage_table: StageTable | None # though in name it's prev stage table, it tracks the immediate later stage table (backward recursive DP)
    _conn : db.Connection
    _cursor : db.Cursor

    def __init__(self, prev_stage_table=None):
        StageTable.instance_count += 1
        self._instance_id = StageTable.instance_count

        self._prev_stage_table=prev_stage_table
        self._conn=self.db.connect(":memory:")
        self._cursor=self._conn.cursor()
        
        # Setup stage_table
        self._cursor.execute("""
            CREATE TABLE stage_table (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                storage REAL,
                penstock REAL,
                benefit REAL,
                new_storage REAL,
                value REAL
            )
        """)
        
        # Setup bests_table containing the max. return (value) and corresponding best penstock release(s)
        self._cursor.execute("""
            CREATE TABLE bests_table (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                storage REAL,
                value_max REAL
            )
        """)
        
        self._conn.commit()
        
    def add(self, storage, penstock, benefit, new_storage):
        value=benefit + (0 if self._prev_stage_table is None else self._prev_stage_table.get_value_max(new_storage))
        self._cursor.execute(f"INSERT INTO stage_table (storage, penstock, benefit, new_storage, value) VALUES ({storage}, {penstock}, {benefit}, {new_storage}, {value})")
        self._conn.commit()

    def get_value_max(self, storage):
        self._cursor.execute(f"SELECT value_max FROM bests_table WHERE storage={storage}")
        row = self._cursor.fetchone() # it is only possible to return at most one entry for this storage
        if row is None:
            raise ValueError(f"bests_table entry not found for storage={storage}")
        return row[0]
    
    def consolidate(self, dump_to_file=False):
        # should be called when all add() ops have been completed. triggers computation of the bests_table

        self._cursor.execute("""
                             INSERT INTO bests_table (storage, value_max)
                             SELECT storage, MAX(value) AS value_max FROM stage_table GROUP BY storage""")
        self._conn.commit()

        if dump_to_file:
            self._dump_db_to_file()

    def _dump_db_to_file(self):
        file_con = self.db.connect(f"Stage{self._instance_id}.db")

        # stream the memory data directly into the file
        self._conn.backup(file_con)

        # close the file connection
        file_con.close()

    def get_penstock_for_value(self, value, storage) -> list[float]:
        # returns the penstock release corresponding to the specified value. multiple penstocks can be returned

        self._cursor.execute(f"SELECT penstock FROM stage_table WHERE value={value} AND storage={storage}")
        rows = self._cursor.fetchall()
        if not rows:
            raise ValueError(f"stage_table entry not found for value={value} AND storage={storage}")
        
        retval=[]
        for row in rows:
            retval.append(row[0])
        return retval
    
    def get_new_storage_for_penstock(self, penstock, storage) -> float:
        # returns the new storage for given penstock and storage combo

        self._cursor.execute("SELECT new_storage FROM stage_table WHERE penstock = ? AND storage = ?", (penstock, storage))
        row = self._cursor.fetchone()
        if row is None:
            raise ValueError(f"stage_table entry not found for penstock={penstock} and storage={storage}")
        return row[0]

    def get_best_penstock_chain(self, storage):
        # get the penstock release policy for the given storage that has the highest value

        retval={
            "value_max":0,
            "penstock_chain":[] # list of penstock release decisions from this stage on
        }

        value_max = self.get_value_max(storage) # total value possible for this storage
        retval["value_max"] = value_max

        penstocks_for_value = self.get_penstock_for_value(value_max, storage) # best penstock release decision(s) for this value and storage
        print(value_max)

        penstock_for_value = penstocks_for_value[0] # take just the first one

        corresponding_new_storage = self.get_new_storage_for_penstock(penstock_for_value, storage)

        if self._prev_stage_table is not None:
            # now we pull up the next stage table, ask it for the best penstock chain(s)
            chain_dict = self._prev_stage_table.get_best_penstock_chain(corresponding_new_storage)
            retval["penstock_chain"] = [penstock_for_value, *chain_dict["penstock_chain"]]
        else:
            # this is the last stage table. end of penstock chain
            retval["penstock_chain"] = [penstock_for_value]
            
        return retval





prev_stage_table:StageTable = None
stage_table:StageTable
for stage in reversed(range(NUM_STAGES)):
    # starts building table from the last stage to the first

    stage_table=StageTable(prev_stage_table=prev_stage_table)

    for storage in range(STORAGE_MIN, STORAGE_CAP+STORAGE_GRANULARITY, STORAGE_GRANULARITY):
        # start filling entries for each storage value

        inflow_at_stage = inflows[stage]
        for penstock in range(0, min(PENSTOCK_CAP, storage - STORAGE_MIN) + PENSTOCK_GRANULARITY + inflow_at_stage, PENSTOCK_GRANULARITY):
            # start filling entries for storage->penstock release

            new_storage, overflow=new_storage_fn(storage, penstock, inflow_at_stage) # calc. next storage after releasing penstock
            benefit=benefit_fn(penstock+overflow, storage) # calc. benefit for this penstock release and storage
            stage_table.add(storage=storage, penstock=penstock, benefit=benefit, new_storage=new_storage)

    stage_table.consolidate(dump_to_file=True)
    prev_stage_table=stage_table

# at this point, stage_table will be the first stage table with the highest value function possible for the problem
solution = stage_table.get_best_penstock_chain(0)
print(solution)